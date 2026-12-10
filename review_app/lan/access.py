"""Access rules for authenticated browser routes in both deployment modes."""

from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from review_app.backend.db.models import Project
from review_app.lan.accounts import account_projects


@dataclass(frozen=True)
class AuthenticatedAccount:
    name: str
    username: str
    display_name: str | None
    role: str


@dataclass(frozen=True)
class AccessPolicy:
    shared: bool

    def can_manage(self, request: Request) -> bool:
        account = getattr(request.state, "account", None)
        return not self.shared or (account is not None and account.role == "admin")

    def require_admin(self, request: Request) -> None:
        if not self.can_manage(request):
            raise HTTPException(403, "Admin access required")

    def require_shared_admin(self, request: Request) -> AuthenticatedAccount:
        if not self.shared:
            raise HTTPException(403, "Admin access required")
        self.require_admin(request)
        return request.state.account

    def project_scope(self, session: Session, request: Request) -> set[str] | None:
        """Return the granted project IDs, or None for unrestricted access."""
        if self.can_manage(request):
            return None
        account = getattr(request.state, "account", None)
        return account_projects(session, account) if account is not None else set()

    def require_project(
        self, session: Session, request: Request, project_id: str, *, admin: bool = False
    ) -> Project:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        if self.shared and getattr(request.state, "account", None) is None:
            if admin:
                self.require_admin(request)
            raise HTTPException(401, "Sign in required")
        permitted = self.project_scope(session, request)
        if permitted is not None and project_id not in permitted:
            raise HTTPException(404, "Project not found")
        if admin:
            self.require_admin(request)
        return project
