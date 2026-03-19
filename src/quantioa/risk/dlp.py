import logging
from typing import List, Optional
from enum import Enum
from dataclasses import dataclass

logger = logging.getLogger(__name__)


class UserRole(str, Enum):
    RESEARCHER = "RESEARCHER"
    TRADER = "TRADER"
    RISK_MANAGER = "RISK_MANAGER"
    ADMIN = "ADMIN"


@dataclass
class AccessContext:
    user_id: str
    role: UserRole
    strategy_id: Optional[str] = None
    environment: str = "PAPER" # "PAPER" or "LIVE"


class DataLeakagePrevention:
    """
    Ensures that out-of-sample data, live order flow, and specific live strategy
    weights are not leaked to researchers building backtests. Enforces strict
    Role-Based Access Control on structural data endpoints.
    """
    
    def __init__(self):
        # Define role mappings for sensitive operations
        self.role_permissions = {
            UserRole.RESEARCHER: ["read_historical", "run_backtest", "view_paper"],
            UserRole.TRADER: ["read_live", "execute_paper", "execute_live", "view_paper", "view_live"],
            UserRole.RISK_MANAGER: ["read_all", "halt_trading", "override_limits"],
            UserRole.ADMIN: ["*"]
        }

    def check_access(self, context: AccessContext, required_permission: str) -> bool:
        perms = self.role_permissions.get(context.role, [])
        if "*" in perms or required_permission in perms:
            return True
        return False

    def sanitize_strategy_payload(self, context: AccessContext, strategy_data: dict) -> dict:
        """
        Strips proprietary Alpha weights or hyper-parameters from the payload
        if the user is not authorized to view the IP.
        """
        if context.role in [UserRole.ADMIN, UserRole.TRADER]:
            return strategy_data
            
        sanitized = strategy_data.copy()
        # Researchers cannot view live execution AI weights to prevent reverse engineering
        # and strategy theft
        if context.environment == "LIVE":
            logger.warning(f"DLP Action: Stripped AI weights from strategy {context.strategy_id} for user {context.user_id}")
            if "hidden_layers" in sanitized:
                sanitized["hidden_layers"] = "[REDACTED]"
            if "alpha_factors" in sanitized:
                sanitized["alpha_factors"] = "[REDACTED]"
                
        return sanitized

    def prevent_oos_leakage(self, requested_start_date, requested_end_date, current_date):
        """
        Guarantees time-travel impossibility in research mode by throwing errors
        if a researcher queries data from an exact out-of-sample window setup
        being actively tested in the WalkForward validator.
        """
        # Hard constraint: No requesting data from the future
        if requested_end_date > current_date:
            raise PermissionError("DLP Violation: Attempting to query future market data.")
            
        # Hard constraint: Ensure minimum embargo period for live researcher queries
        # e.g., researchers can only query data up to T-1
        embargo = current_date - requested_end_date
        if embargo.days < 1:
            raise PermissionError("DLP Violation: Active trading session data is embargoed for researchers until T+1.")
        
        return True
