"""security hardening schema

Adds the persisted state the signed-mint, purchase, ledger, session,
deployment, access-control and wallet-identity behaviours need.

Purely additive: no baseline table is rebuilt and no existing column is
altered. `invest.deploy_state` keeps its integer codes (3 = deploying,
4 = failed are added to the documented set) so the current admin and investor
frontends keep reading it, while the new deployment evidence columns record
the WASM hash and signer public key the reconciliation task compares.

Revision ID: 9a1c4e7d2b30
Revises: 64669b809089
Create Date: 2026-12-02 12:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9a1c4e7d2b30'
down_revision = '64669b809089'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'users',
        sa.Column('token_version', sa.Integer(), server_default='0', nullable=False),
    )

    op.add_column('invest', sa.Column('signer_public_key_hex', sa.String(length=64), nullable=True))
    op.add_column('invest', sa.Column('wasm_hash', sa.String(length=64), nullable=True))
    op.add_column('invest', sa.Column('deploy_claimed_at', sa.DateTime(), nullable=True))
    op.add_column('invest', sa.Column('deployed_at', sa.DateTime(), nullable=True))
    op.add_column('invest', sa.Column('deploy_failed_reason', sa.String(length=500), nullable=True))

    op.create_table(
        'invest_order',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('invest_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=10), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('amount', sa.BigInteger(), nullable=False),
        sa.Column('unit_price', sa.BigInteger(), nullable=False),
        sa.Column('total_payment', sa.BigInteger(), nullable=False),
        sa.Column('payment_token', sa.String(length=200), nullable=False),
        sa.Column('treasury_address', sa.String(length=200), nullable=False),
        sa.Column('contract_address', sa.String(length=200), nullable=True),
        sa.Column('network', sa.String(length=20), nullable=False),
        sa.Column('phase', sa.String(length=50), nullable=True),
        sa.Column('country', sa.String(length=2), nullable=True),
        sa.Column('wallet_address', sa.String(length=200), nullable=True, comment='payer wallet, when known'),
        sa.Column('proof_file', sa.String(length=300), nullable=True, comment='fiat payment proof upload'),
        sa.Column('verified_by', sa.Integer(), nullable=True),
        sa.Column('verified_at', sa.DateTime(), nullable=True),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.Column('date_modified', sa.DateTime(), nullable=False),
        sa.CheckConstraint("kind IN ('fiat', 'crypto')", name='ck_invest_order_kind'),
        sa.CheckConstraint(
            "status IN ('created', 'pending_payment', 'submitted', 'approved', "
            "'confirmed', 'rejected', 'failed')",
            name='ck_invest_order_status',
        ),
        sa.CheckConstraint('amount > 0', name='ck_invest_order_amount_positive'),
        sa.CheckConstraint('unit_price > 0', name='ck_invest_order_unit_price_positive'),
        sa.CheckConstraint('total_payment > 0', name='ck_invest_order_total_payment_positive'),
        sa.CheckConstraint('total_payment = amount * unit_price', name='ck_invest_order_total_exact'),
        sa.CheckConstraint(
            "network IN ('testnet', 'mainnet', 'futurenet')",
            name='ck_invest_order_network',
        ),
        sa.ForeignKeyConstraint(['invest_id'], ['invest.id'], ),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.ForeignKeyConstraint(['verified_by'], ['users_admins.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_invest_order_invest_id'), 'invest_order', ['invest_id'], unique=False)
    op.create_index(op.f('ix_invest_order_user_id'), 'invest_order', ['user_id'], unique=False)

    op.create_table(
        'mint_quote',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('quote_id', sa.String(length=32), nullable=False, comment='hex of the 16-byte quote id'),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('invest_id', sa.Integer(), nullable=False),
        sa.Column('order_id', sa.String(length=36), nullable=False),
        sa.Column('wallet_address', sa.String(length=200), nullable=False),
        sa.Column('amount', sa.BigInteger(), nullable=False),
        sa.Column('unit_price', sa.BigInteger(), nullable=False),
        sa.Column('total_payment', sa.BigInteger(), nullable=False),
        sa.Column('rounding_residual', sa.BigInteger(), nullable=False, comment='price-ingestion rounding residual, recorded for audit'),
        sa.Column('payment_token', sa.String(length=200), nullable=False),
        sa.Column('treasury_address', sa.String(length=200), nullable=False),
        sa.Column('network', sa.String(length=20), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('consumed_at', sa.DateTime(), nullable=True),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.CheckConstraint('amount > 0', name='ck_mint_quote_amount_positive'),
        sa.CheckConstraint('unit_price > 0', name='ck_mint_quote_unit_price_positive'),
        sa.CheckConstraint('total_payment > 0', name='ck_mint_quote_total_payment_positive'),
        sa.CheckConstraint('total_payment = amount * unit_price', name='ck_mint_quote_total_exact'),
        sa.CheckConstraint(
            "network IN ('testnet', 'mainnet', 'futurenet')",
            name='ck_mint_quote_network',
        ),
        sa.ForeignKeyConstraint(['invest_id'], ['invest.id'], ),
        sa.ForeignKeyConstraint(['order_id'], ['invest_order.id'], ),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('quote_id', name='uq_mint_quote_quote_id'),
    )
    op.create_index(op.f('ix_mint_quote_invest_id'), 'mint_quote', ['invest_id'], unique=False)
    op.create_index(op.f('ix_mint_quote_order_id'), 'mint_quote', ['order_id'], unique=False)
    op.create_index(op.f('ix_mint_quote_user_id'), 'mint_quote', ['user_id'], unique=False)

    op.create_table(
        'payment_receipt',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('order_id', sa.String(length=36), nullable=False),
        sa.Column('network', sa.String(length=20), nullable=False),
        sa.Column('tx_hash', sa.String(length=80), nullable=False, comment='transaction hash, unique per network'),
        sa.Column('contract_address', sa.String(length=200), nullable=False),
        sa.Column('function_name', sa.String(length=50), nullable=False),
        sa.Column('caller_address', sa.String(length=200), nullable=False),
        sa.Column('amount', sa.BigInteger(), nullable=False),
        sa.Column('total_payment', sa.BigInteger(), nullable=False),
        sa.Column('payment_token', sa.String(length=200), nullable=False),
        sa.Column('treasury_address', sa.String(length=200), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('failure_reason', sa.String(length=500), nullable=True),
        sa.Column('confirmed_at', sa.DateTime(), nullable=True),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.Column('date_modified', sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'paid', 'failed')",
            name='ck_payment_receipt_status',
        ),
        sa.CheckConstraint(
            "function_name IN ('user_mint', 'user_mint_with_token')",
            name='ck_payment_receipt_function',
        ),
        sa.CheckConstraint(
            "network IN ('testnet', 'mainnet', 'futurenet')",
            name='ck_payment_receipt_network',
        ),
        sa.CheckConstraint('amount > 0', name='ck_payment_receipt_amount_positive'),
        sa.CheckConstraint('total_payment > 0', name='ck_payment_receipt_total_payment_positive'),
        sa.ForeignKeyConstraint(['order_id'], ['invest_order.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('order_id', name='uq_payment_receipt_order_id'),
        sa.UniqueConstraint('network', 'tx_hash', name='uq_payment_receipt_network_tx_hash'),
    )

    op.create_table(
        'custodial_position',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('invest_id', sa.Integer(), nullable=False),
        sa.Column('order_id', sa.String(length=36), nullable=False),
        sa.Column('amount', sa.BigInteger(), nullable=False),
        sa.Column('available_amount', sa.BigInteger(), nullable=False),
        sa.Column('delivered_amount', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.Column('date_modified', sa.DateTime(), nullable=False),
        sa.CheckConstraint('amount > 0', name='ck_custodial_position_amount_positive'),
        sa.CheckConstraint(
            'available_amount >= 0',
            name='ck_custodial_position_available_non_negative',
        ),
        sa.CheckConstraint(
            'delivered_amount >= 0',
            name='ck_custodial_position_delivered_non_negative',
        ),
        sa.CheckConstraint(
            'available_amount + delivered_amount <= amount',
            name='ck_custodial_position_within_entitlement',
        ),
        sa.CheckConstraint(
            "status IN ('held', 'delivering', 'delivered')",
            name='ck_custodial_position_status',
        ),
        sa.ForeignKeyConstraint(['invest_id'], ['invest.id'], ),
        sa.ForeignKeyConstraint(['order_id'], ['invest_order.id'], ),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('order_id', name='uq_custodial_position_order_id'),
    )
    op.create_index(op.f('ix_custodial_position_invest_id'), 'custodial_position', ['invest_id'], unique=False)
    op.create_index(op.f('ix_custodial_position_user_id'), 'custodial_position', ['user_id'], unique=False)

    op.create_table(
        'idempotency_key',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('idempotency_key', sa.String(length=128), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('command', sa.String(length=100), nullable=False),
        sa.Column('request_hash', sa.String(length=64), nullable=False),
        sa.Column('response_status', sa.Integer(), nullable=True),
        sa.Column('response_body', sa.Text(), nullable=True),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('idempotency_key', name='uq_idempotency_key_key'),
    )
    op.create_index(op.f('ix_idempotency_key_user_id'), 'idempotency_key', ['user_id'], unique=False)

    op.create_table(
        'user_session',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('token_family', sa.String(length=36), nullable=False),
        sa.Column('refresh_token_hash', sa.String(length=64), nullable=False),
        sa.Column('csrf_token_hash', sa.String(length=64), nullable=False),
        sa.Column('is_revoked', sa.Boolean(), nullable=False),
        sa.Column('revoked_reason', sa.String(length=100), nullable=True),
        sa.Column('user_agent', sa.String(length=255), nullable=True),
        sa.Column('ip_address', sa.String(length=45), nullable=True),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('refresh_token_hash', name='uq_user_session_refresh_token_hash'),
    )
    op.create_index(op.f('ix_user_session_token_family'), 'user_session', ['token_family'], unique=False)
    op.create_index(op.f('ix_user_session_user_id'), 'user_session', ['user_id'], unique=False)

    op.create_table(
        'admin_invest_scope',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('admin_id', sa.Integer(), nullable=False),
        sa.Column('invest_id', sa.Integer(), nullable=False),
        sa.Column('granted_by', sa.Integer(), nullable=True),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['admin_id'], ['users_admins.id'], ),
        sa.ForeignKeyConstraint(['granted_by'], ['users_admins.id'], ),
        sa.ForeignKeyConstraint(['invest_id'], ['invest.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('admin_id', 'invest_id', name='uq_admin_invest_scope_admin_invest'),
    )
    op.create_index(op.f('ix_admin_invest_scope_admin_id'), 'admin_invest_scope', ['admin_id'], unique=False)
    op.create_index(op.f('ix_admin_invest_scope_invest_id'), 'admin_invest_scope', ['invest_id'], unique=False)

    op.create_table(
        'wallet_binding',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('wallet_address', sa.String(length=200), nullable=False),
        sa.Column('network', sa.String(length=20), nullable=False),
        sa.Column('bound_at', sa.DateTime(), nullable=False),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', name='uq_wallet_binding_user_id'),
        sa.UniqueConstraint('wallet_address', name='uq_wallet_binding_wallet_address'),
    )

    op.create_table(
        'wallet_binding_history',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('wallet_address', sa.String(length=200), nullable=False),
        sa.Column('network', sa.String(length=20), nullable=False),
        sa.Column('acting_user_id', sa.Integer(), nullable=True),
        sa.Column('bound_at', sa.DateTime(), nullable=False),
        sa.Column('revoked_at', sa.DateTime(), nullable=False),
        sa.Column('reason', sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(['acting_user_id'], ['users.id'], ),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_wallet_binding_history_user_id'), 'wallet_binding_history', ['user_id'], unique=False)

    op.create_table(
        'profit_distribution',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('invest_id', sa.Integer(), nullable=False),
        sa.Column('period_id', sa.String(length=50), nullable=False),
        sa.Column('total_amount', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('date_created', sa.DateTime(), nullable=False),
        sa.Column('date_modified', sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'paid', 'failed')",
            name='ck_profit_distribution_status',
        ),
        sa.CheckConstraint('total_amount > 0', name='ck_profit_distribution_amount_positive'),
        sa.ForeignKeyConstraint(['invest_id'], ['invest.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('invest_id', 'period_id', name='uq_profit_distribution_invest_period'),
    )
    op.create_index(op.f('ix_profit_distribution_invest_id'), 'profit_distribution', ['invest_id'], unique=False)


def downgrade() -> None:
    # The explicit indexes on FK columns are intentionally not dropped first:
    # MySQL refuses to drop an index that backs a foreign key (error 1553), and
    # DROP TABLE removes both the index and the constraint on every dialect.
    op.drop_table('profit_distribution')

    op.drop_table('wallet_binding_history')

    op.drop_table('wallet_binding')

    op.drop_table('admin_invest_scope')

    op.drop_index(op.f('ix_user_session_token_family'), table_name='user_session')
    op.drop_table('user_session')

    op.drop_table('idempotency_key')

    op.drop_table('custodial_position')

    op.drop_table('payment_receipt')

    op.drop_table('mint_quote')

    op.drop_table('invest_order')

    op.drop_column('invest', 'deploy_failed_reason')
    op.drop_column('invest', 'deployed_at')
    op.drop_column('invest', 'deploy_claimed_at')
    op.drop_column('invest', 'wasm_hash')
    op.drop_column('invest', 'signer_public_key_hex')

    op.drop_column('users', 'token_version')
