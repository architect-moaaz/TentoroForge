"""merge access requests with alerts keys embeds

Revision ID: mg1224_studio_merge
Revises: ar1222_studio_access_requests, ds1224_studio_embeds
Create Date: 2026-12-23 10:08:50.599056
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'mg1224_studio_merge'
down_revision: Union[str, None] = ('ar1222_studio_access_requests', 'ds1224_studio_embeds')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
