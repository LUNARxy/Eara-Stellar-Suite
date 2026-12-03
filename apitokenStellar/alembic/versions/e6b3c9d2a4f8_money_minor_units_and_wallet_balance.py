"""money as integer minor units and materialized wallet balance

Moves monetary storage to integer minor units and makes `wallet_balance` the
authoritative fiat wallet ledger.

Backfill rules (from the task):
  * `users_invest` rows with `buy_subtype = 3` are the crypto flow, already in
    XLM stroops: their values are kept as integers.
  * every other `users_invest` row is legacy EUR: multiplied by 100.
  * `invest_mint_phases.price_fiat`, `invest_profit.profit` and
    `invest.total_amount_invested_completed` are EUR: multiplied by 100.
  * `wallet_balance` is rebuilt from the EUR wallet movements
    (+30 DEPOSIT, -31 CLAIM, -33 TO_INVEST). A negative result fails the CHECK
    on purpose: the data must be fixed, not clamped.

Revision ID: e6b3c9d2a4f8
Revises: c4d8e2f1a9b7
Create Date: 2026-12-02 15:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'e6b3c9d2a4f8'
down_revision = 'c4d8e2f1a9b7'
branch_labels = None
depends_on = None


def _add_backfill_drop_rename(
    table: str,
    columns,
    backfill_sql: str,
    checks,
    nullable: bool = False,
):
    """Add `_minor` columns, backfill, drop the float originals, rename.

    The two batches matter on SQLite: each `batch_alter_table` recreates the
    table and copies values by column name, so the new columns must exist and be
    populated before the originals disappear, and the rename is a separate copy.
    """
    with op.batch_alter_table(table) as batch:
        for column in columns:
            batch.add_column(sa.Column(f"{column}_minor", sa.BigInteger(), nullable=True))

    op.execute(backfill_sql)

    with op.batch_alter_table(table) as batch:
        for column in columns:
            batch.drop_column(column)

    with op.batch_alter_table(table) as batch:
        for column in columns:
            batch.alter_column(
                f"{column}_minor",
                new_column_name=column,
                existing_type=sa.BigInteger(),
                existing_nullable=True,
                nullable=nullable,
            )
        for name, condition in checks:
            batch.create_check_constraint(name, condition)


def upgrade() -> None:
    # --- wallet balance, rebuilt from the EUR movements --------------------
    op.create_table(
        'wallet_balance',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('balance', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('date_modified', sa.DateTime(), nullable=False),
        sa.CheckConstraint('balance >= 0', name='ck_wallet_balance_non_negative'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.execute(
        """
        INSERT INTO wallet_balance (user_id, balance, date_modified)
        SELECT user_id,
               ROUND(SUM(CASE
                   WHEN type = 30 THEN value
                   WHEN type IN (31, 33) THEN -value
                   ELSE 0 END) * 100),
               CURRENT_TIMESTAMP
        FROM users_invest
        WHERE type IN (30, 31, 33)
        GROUP BY user_id
        """
    )

    # --- users_invest ------------------------------------------------------
    with op.batch_alter_table('users_invest') as batch:
        batch.add_column(sa.Column('currency', sa.String(length=8), nullable=True))

    op.execute(
        """
        UPDATE users_invest SET
            currency = CASE WHEN buy_subtype = 3 THEN 'XLM' ELSE 'EUR' END
        """
    )
    _add_backfill_drop_rename(
        'users_invest',
        ['price_token', 'value', 'fees'],
        """
        UPDATE users_invest SET
            price_token_minor = CASE
                WHEN buy_subtype = 3 THEN ROUND(price_token)
                ELSE ROUND(price_token * 100) END,
            value_minor = CASE
                WHEN buy_subtype = 3 THEN ROUND(value)
                ELSE ROUND(value * 100) END,
            fees_minor = CASE
                WHEN buy_subtype = 3 THEN 0
                ELSE ROUND(fees * 100) END
        """,
        [
            ('ck_users_invest_price_non_negative', 'price_token >= 0'),
            ('ck_users_invest_value_non_negative', 'value >= 0'),
            ('ck_users_invest_fees_non_negative', 'fees >= 0'),
            ('ck_users_invest_currency', "currency IN ('EUR', 'XLM')"),
        ],
    )
    with op.batch_alter_table('users_invest') as batch:
        batch.alter_column(
            'currency',
            existing_type=sa.String(length=8),
            existing_nullable=True,
            nullable=False,
            server_default='EUR',
        )

    # --- phase price, profit total and completed investment total ----------
    _add_backfill_drop_rename(
        'invest_mint_phases',
        ['price_fiat'],
        """
        UPDATE invest_mint_phases SET price_fiat_minor = ROUND(price_fiat * 100)
        WHERE price_fiat IS NOT NULL
        """,
        [],
        nullable=True,
    )
    with op.batch_alter_table('invest_mint_phases') as batch:
        batch.create_check_constraint(
            'ck_invest_mint_phases_price_non_negative',
            'price_fiat IS NULL OR price_fiat >= 0',
        )

    _add_backfill_drop_rename(
        'invest_profit',
        ['profit'],
        "UPDATE invest_profit SET profit_minor = ROUND(profit * 100)",
        [('ck_invest_profit_non_negative', 'profit >= 0')],
    )

    _add_backfill_drop_rename(
        'invest',
        ['total_amount_invested_completed'],
        """
        UPDATE invest SET total_amount_invested_completed_minor =
            ROUND(total_amount_invested_completed * 100)
        WHERE total_amount_invested_completed IS NOT NULL
        """,
        [],
        nullable=True,
    )
    with op.batch_alter_table('invest') as batch:
        batch.create_check_constraint(
            'ck_invest_total_completed_non_negative',
            'total_amount_invested_completed IS NULL OR total_amount_invested_completed >= 0',
        )


def downgrade() -> None:
    # Back to external units: EUR / 100, XLM unchanged.
    with op.batch_alter_table('invest') as batch:
        batch.drop_constraint('ck_invest_total_completed_non_negative', type_='check')
        batch.alter_column(
            'total_amount_invested_completed',
            new_column_name='total_amount_invested_completed_minor',
            existing_type=sa.BigInteger(),
            existing_nullable=True,
            nullable=True,
        )
    op.execute(
        """
        UPDATE invest SET total_amount_invested_completed_minor =
            total_amount_invested_completed_minor / 100.0
        WHERE total_amount_invested_completed_minor IS NOT NULL
        """
    )
    with op.batch_alter_table('invest') as batch:
        batch.alter_column(
            'total_amount_invested_completed_minor',
            new_column_name='total_amount_invested_completed',
            existing_type=sa.BigInteger(),
            type_=sa.Float(),
            existing_nullable=True,
            nullable=True,
        )

    with op.batch_alter_table('invest_profit') as batch:
        batch.drop_constraint('ck_invest_profit_non_negative', type_='check')
        batch.alter_column(
            'profit',
            new_column_name='profit_minor',
            existing_type=sa.BigInteger(),
            existing_nullable=False,
            nullable=False,
        )
    op.execute("UPDATE invest_profit SET profit_minor = profit_minor / 100.0")
    with op.batch_alter_table('invest_profit') as batch:
        batch.alter_column(
            'profit_minor',
            new_column_name='profit',
            existing_type=sa.BigInteger(),
            type_=sa.Float(),
            existing_nullable=False,
            nullable=False,
        )

    with op.batch_alter_table('invest_mint_phases') as batch:
        batch.drop_constraint(
            'ck_invest_mint_phases_price_non_negative', type_='check'
        )
        batch.alter_column(
            'price_fiat',
            new_column_name='price_fiat_minor',
            existing_type=sa.BigInteger(),
            existing_nullable=True,
            nullable=True,
        )
    op.execute(
        """
        UPDATE invest_mint_phases SET price_fiat_minor = price_fiat_minor / 100.0
        WHERE price_fiat_minor IS NOT NULL
        """
    )
    with op.batch_alter_table('invest_mint_phases') as batch:
        batch.alter_column(
            'price_fiat_minor',
            new_column_name='price_fiat',
            existing_type=sa.BigInteger(),
            type_=sa.Float(),
            existing_nullable=True,
            nullable=True,
        )

    for name in (
        'ck_users_invest_currency',
        'ck_users_invest_fees_non_negative',
        'ck_users_invest_value_non_negative',
        'ck_users_invest_price_non_negative',
    ):
        with op.batch_alter_table('users_invest') as batch:
            batch.drop_constraint(name, type_='check')

    with op.batch_alter_table('users_invest') as batch:
        for column in ('price_token', 'value', 'fees'):
            batch.alter_column(
                column,
                new_column_name=f'{column}_minor',
                existing_type=sa.BigInteger(),
                existing_nullable=False,
                nullable=False,
            )
    op.execute(
        """
        UPDATE users_invest SET
            price_token_minor = CASE WHEN currency = 'XLM'
                THEN price_token_minor ELSE price_token_minor / 100.0 END,
            value_minor = CASE WHEN currency = 'XLM'
                THEN value_minor ELSE value_minor / 100.0 END,
            fees_minor = CASE WHEN currency = 'XLM'
                THEN fees_minor ELSE fees_minor / 100.0 END
        """
    )
    with op.batch_alter_table('users_invest') as batch:
        for column in ('price_token', 'value', 'fees'):
            batch.alter_column(
                f'{column}_minor',
                new_column_name=column,
                existing_type=sa.BigInteger(),
                type_=sa.Float(),
                existing_nullable=False,
                nullable=False,
            )
        batch.drop_column('currency')

    op.drop_table('wallet_balance')
