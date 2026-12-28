"""merge the studio merge head with two-step sign-in

Revision ID: mg1228_smithv5_merge
Revises: mg1224_studio_merge, ts1223_two_step_sign_in
Create Date: 2026-12-28
"""
from typing import Sequence, Union


# revision identifiers, used by Alembic.
revision: str = "mg1228_smithv5_merge"
down_revision: Union[str, None] = ("mg1224_studio_merge", "ts1223_two_step_sign_in")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
