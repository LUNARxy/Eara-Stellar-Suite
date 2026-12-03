"""Schema foundation for the security-hardening change.

These tables are the persisted state the signed-mint, purchase, ledger,
session, deployment and access-control behaviours need. They are created by
Alembic (baseline `64669b809089`, then the revision that adds this module), not
by `create_all()`.

Money columns are integer minor units; the database CHECK constraints are the
last line of defence described in `financial-ledger` and the invariants table
in the change's `design.md`.
"""

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from api.v1.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InvestOrder(Base):
    """One purchase attempt, fiat-custodial or crypto self-service.

    `id` is the order id clients poll by. The fiat and crypto machines share
    the table because the receipt verifier compares the same canonical fields
    for both; `kind` records which state machine applies.
    """

    __tablename__ = "invest_order"
    __table_args__ = (
        CheckConstraint("kind IN ('fiat', 'crypto')", name="ck_invest_order_kind"),
        CheckConstraint(
            "status IN ('created', 'pending_payment', 'submitted', 'approved', "
            "'confirmed', 'rejected', 'failed')",
            name="ck_invest_order_status",
        ),
        CheckConstraint("amount > 0", name="ck_invest_order_amount_positive"),
        CheckConstraint("unit_price > 0", name="ck_invest_order_unit_price_positive"),
        CheckConstraint(
            "total_payment > 0", name="ck_invest_order_total_payment_positive"
        ),
        CheckConstraint(
            "total_payment = amount * unit_price",
            name="ck_invest_order_total_exact",
        ),
        CheckConstraint("network IN ('testnet', 'mainnet', 'futurenet')",
                        name="ck_invest_order_network"),
    )

    id = Column(String(36), primary_key=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    invest_id = Column(Integer, ForeignKey("invest.id"), nullable=False, index=True)

    kind = Column(String(10), nullable=False)
    status = Column(String(20), nullable=False, default="created")

    amount = Column(BigInteger, nullable=False)
    unit_price = Column(BigInteger, nullable=False)
    total_payment = Column(BigInteger, nullable=False)

    payment_token = Column(String(200), nullable=False)
    treasury_address = Column(String(200), nullable=False)
    contract_address = Column(String(200), nullable=True)
    network = Column(String(20), nullable=False)

    phase = Column(String(50), nullable=True)
    country = Column(String(2), nullable=True)
    wallet_address = Column(String(200), nullable=True, comment="payer wallet, when known")

    proof_file = Column(String(300), nullable=True, comment="fiat payment proof upload")
    # `encrypted` for the enveloped key form (`documents/payment_proof/...`),
    # NULL for a proof stored before document encryption.
    proof_storage_kind = Column(String(16), nullable=True)
    proof_sha256 = Column(String(64), nullable=True)
    verified_by = Column(Integer, ForeignKey("users_admins.id"), nullable=True)
    verified_at = Column(DateTime, nullable=True)

    date_created = Column(DateTime, nullable=False, default=_utcnow)
    date_modified = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class MintQuote(Base):
    """A server-issued, expiring and single-use price commitment.

    `quote_id` is the hex form of the 16-byte value the contract receives in
    the signed preimage. `consumed_at` is the single-use marker; the quote is
    consumed in the same transaction that signs the mint.
    """

    __tablename__ = "mint_quote"
    __table_args__ = (
        UniqueConstraint("quote_id", name="uq_mint_quote_quote_id"),
        CheckConstraint("amount > 0", name="ck_mint_quote_amount_positive"),
        CheckConstraint("unit_price > 0", name="ck_mint_quote_unit_price_positive"),
        CheckConstraint(
            "total_payment > 0", name="ck_mint_quote_total_payment_positive"
        ),
        CheckConstraint(
            "total_payment = amount * unit_price", name="ck_mint_quote_total_exact"
        ),
        CheckConstraint("network IN ('testnet', 'mainnet', 'futurenet')",
                        name="ck_mint_quote_network"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    quote_id = Column(String(32), nullable=False, comment="hex of the 16-byte quote id")
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    invest_id = Column(Integer, ForeignKey("invest.id"), nullable=False, index=True)
    order_id = Column(String(36), ForeignKey("invest_order.id"), nullable=False, index=True)

    wallet_address = Column(String(200), nullable=False)
    amount = Column(BigInteger, nullable=False)
    unit_price = Column(BigInteger, nullable=False)
    total_payment = Column(BigInteger, nullable=False)
    rounding_residual = Column(
        BigInteger, nullable=False, default=0,
        comment="price-ingestion rounding residual, recorded for audit",
    )
    payment_token = Column(String(200), nullable=False)
    treasury_address = Column(String(200), nullable=False)
    network = Column(String(20), nullable=False)

    expires_at = Column(DateTime, nullable=False)
    consumed_at = Column(DateTime, nullable=True)
    date_created = Column(DateTime, nullable=False, default=_utcnow)


class PaymentReceipt(Base):
    """The payment attempt and its on-chain evidence.

    One record per order (UNIQUE(order_id)) and at most one credit per
    transaction on a network (UNIQUE(network, tx_hash)); the receipt verifier
    compares the remaining columns against the stored order before crediting.
    """

    __tablename__ = "payment_receipt"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_payment_receipt_order_id"),
        UniqueConstraint("network", "tx_hash", name="uq_payment_receipt_network_tx_hash"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'paid', 'failed')",
            name="ck_payment_receipt_status",
        ),
        CheckConstraint(
            "function_name IN ('user_mint', 'user_mint_with_token')",
            name="ck_payment_receipt_function",
        ),
        CheckConstraint("network IN ('testnet', 'mainnet', 'futurenet')",
                        name="ck_payment_receipt_network"),
        CheckConstraint("amount > 0", name="ck_payment_receipt_amount_positive"),
        CheckConstraint(
            "total_payment > 0", name="ck_payment_receipt_total_payment_positive"
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(String(36), ForeignKey("invest_order.id"), nullable=False)

    network = Column(String(20), nullable=False)
    tx_hash = Column(String(80), nullable=False, comment="transaction hash, unique per network")
    contract_address = Column(String(200), nullable=False)
    function_name = Column(String(50), nullable=False)
    caller_address = Column(String(200), nullable=False)

    amount = Column(BigInteger, nullable=False)
    total_payment = Column(BigInteger, nullable=False)
    payment_token = Column(String(200), nullable=False)
    treasury_address = Column(String(200), nullable=False)

    status = Column(String(20), nullable=False, default="pending")
    failure_reason = Column(String(500), nullable=True)
    confirmed_at = Column(DateTime, nullable=True)

    date_created = Column(DateTime, nullable=False, default=_utcnow)
    date_modified = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class CustodialPosition(Base):
    """Off-chain entitlement held by the platform for a fiat buyer.

    `available_amount + delivered_amount <= amount` keeps a position from
    entitling an investor to more tokens than were minted for it; delivery is
    a separate treasury transfer that moves value between the two columns.
    """

    __tablename__ = "custodial_position"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_custodial_position_order_id"),
        CheckConstraint("amount > 0", name="ck_custodial_position_amount_positive"),
        CheckConstraint(
            "available_amount >= 0",
            name="ck_custodial_position_available_non_negative",
        ),
        CheckConstraint(
            "delivered_amount >= 0",
            name="ck_custodial_position_delivered_non_negative",
        ),
        CheckConstraint(
            "available_amount + delivered_amount <= amount",
            name="ck_custodial_position_within_entitlement",
        ),
        CheckConstraint(
            "status IN ('held', 'delivering', 'delivered')",
            name="ck_custodial_position_status",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    invest_id = Column(Integer, ForeignKey("invest.id"), nullable=False, index=True)
    order_id = Column(String(36), ForeignKey("invest_order.id"), nullable=False)

    amount = Column(BigInteger, nullable=False)
    available_amount = Column(BigInteger, nullable=False, default=0)
    delivered_amount = Column(BigInteger, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="held")

    date_created = Column(DateTime, nullable=False, default=_utcnow)
    date_modified = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class CustodialDelivery(Base):
    """One treasury `transfer` that fulfilled custodial entitlement.

    Append-only evidence for a delivery: which position it paid out, how many
    tokens moved, from which treasury to which investor wallet, and the on-chain
    transaction that did it. `UNIQUE(network, tx_hash)` means one transaction
    can be recorded as a delivery at most once, and the row is written in the
    same transaction that moves `available_amount` into `delivered_amount`.
    """

    __tablename__ = "custodial_delivery"
    __table_args__ = (
        UniqueConstraint(
            "network", "tx_hash", name="uq_custodial_delivery_network_tx_hash"
        ),
        CheckConstraint(
            "amount > 0", name="ck_custodial_delivery_amount_positive"
        ),
        CheckConstraint(
            "network IN ('testnet', 'mainnet', 'futurenet')",
            name="ck_custodial_delivery_network",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    position_id = Column(
        Integer, ForeignKey("custodial_position.id"), nullable=False, index=True
    )
    order_id = Column(
        String(36), ForeignKey("invest_order.id"), nullable=False, index=True
    )
    invest_id = Column(Integer, ForeignKey("invest.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    admin_id = Column(
        Integer, ForeignKey("users_admins.id"), nullable=True, index=True
    )

    amount = Column(BigInteger, nullable=False)
    treasury_address = Column(String(200), nullable=False)
    wallet_address = Column(String(200), nullable=False)
    network = Column(String(20), nullable=False)
    tx_hash = Column(String(80), nullable=False)
    idempotency_key = Column(String(128), nullable=True)

    date_created = Column(DateTime, nullable=False, default=_utcnow)


class IdempotencyKey(Base):
    """Exactly one ledger movement per financial command."""

    __tablename__ = "idempotency_key"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_idempotency_key_key"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    idempotency_key = Column(String(128), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    command = Column(String(100), nullable=False)
    request_hash = Column(String(64), nullable=False)
    response_status = Column(Integer, nullable=True)
    response_body = Column(Text, nullable=True)
    date_created = Column(DateTime, nullable=False, default=_utcnow)
    expires_at = Column(DateTime, nullable=True)


class UserSession(Base):
    """Server-side refresh-token session.

    Refresh tokens are stored only as hashes. The family id allows reuse of a
    rotated token to revoke every descendant in one update.
    """

    __tablename__ = "user_session"
    __table_args__ = (
        UniqueConstraint("refresh_token_hash", name="uq_user_session_refresh_token_hash"),
    )

    id = Column(String(36), primary_key=True, nullable=False)
    # No foreign key: the principal is polymorphic, so `user_id` points at
    # `users` or `users_admins` depending on `role`. A FK to `users.id` would
    # reject every administrator session; a single FK cannot cover both tables.
    user_id = Column(Integer, nullable=False, index=True)
    # Which principal table `user_id` belongs to: `users_admins` ids and
    # `users` ids overlap, so the refresh path needs to know where to look.
    role = Column(String(20), nullable=False, default="ROLE_USER", server_default="ROLE_USER")
    token_family = Column(String(36), nullable=False, index=True)
    refresh_token_hash = Column(String(64), nullable=False)
    csrf_token_hash = Column(String(64), nullable=False)
    is_revoked = Column(Boolean, nullable=False, default=False)
    revoked_reason = Column(String(100), nullable=True)
    user_agent = Column(String(255), nullable=True)
    ip_address = Column(String(45), nullable=True)
    date_created = Column(DateTime, nullable=False, default=_utcnow)
    last_used_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=False)


class AdminInvestScope(Base):
    """Persisted tenant scope for a project administrator.

    Absence of a row is a denial; `superadmin` is not represented here and is
    checked by role before this table is consulted.
    """

    __tablename__ = "admin_invest_scope"
    __table_args__ = (
        UniqueConstraint("admin_id", "invest_id", name="uq_admin_invest_scope_admin_invest"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    admin_id = Column(Integer, ForeignKey("users_admins.id"), nullable=False, index=True)
    invest_id = Column(Integer, ForeignKey("invest.id"), nullable=False, index=True)
    granted_by = Column(Integer, ForeignKey("users_admins.id"), nullable=True)
    date_created = Column(DateTime, nullable=False, default=_utcnow)


class WalletBinding(Base):
    """The current wallet of an account, one per account.

    Rebinding moves the previous row to `wallet_binding_history` and inserts
    the new one, so the absolute UNIQUE constraints here only apply to active
    bindings while the audit trail stays append-only.
    """

    __tablename__ = "wallet_binding"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_wallet_binding_user_id"),
        UniqueConstraint("wallet_address", name="uq_wallet_binding_wallet_address"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    wallet_address = Column(String(200), nullable=False)
    network = Column(String(20), nullable=False)
    bound_at = Column(DateTime, nullable=False, default=_utcnow)
    date_created = Column(DateTime, nullable=False, default=_utcnow)


class WalletBindingHistory(Base):
    """Append-only record of revoked wallet bindings."""

    __tablename__ = "wallet_binding_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    wallet_address = Column(String(200), nullable=False)
    network = Column(String(20), nullable=False)
    acting_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    bound_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=False)
    reason = Column(String(200), nullable=True)


class ProfitDistribution(Base):
    """One staged distribution run per invest and period."""

    __tablename__ = "profit_distribution"
    __table_args__ = (
        UniqueConstraint("invest_id", "period_id", name="uq_profit_distribution_invest_period"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'paid', 'failed')",
            name="ck_profit_distribution_status",
        ),
        CheckConstraint(
            "total_amount > 0", name="ck_profit_distribution_amount_positive"
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    invest_id = Column(Integer, ForeignKey("invest.id"), nullable=False, index=True)
    period_id = Column(String(50), nullable=False)
    total_amount = Column(BigInteger, nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    profit_id = Column(Integer, ForeignKey("invest_profit.id"), nullable=True)
    date_created = Column(DateTime, nullable=False, default=_utcnow)
    date_modified = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class ReconciliationReport(Base):
    """One custodial reconciliation run for one investment.

    A new row is appended per run so the operations history is auditable; the
    latest row is the gate that blocks new custodial positions when the ledger
    entitlements exceed the treasury's on-chain balance, when a position lacks
    its receipt/order audit chain, or when the balance could not be read.
    """

    __tablename__ = "reconciliation_report"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ok', 'over_allocated', 'inconsistent', 'unavailable')",
            name="ck_reconciliation_report_status",
        ),
        CheckConstraint(
            "available_total >= 0", name="ck_reconciliation_report_available_non_negative"
        ),
        CheckConstraint(
            "treasury_balance IS NULL OR treasury_balance >= 0",
            name="ck_reconciliation_report_balance_non_negative",
        ),
        CheckConstraint(
            "orphaned_positions >= 0",
            name="ck_reconciliation_report_orphans_non_negative",
        ),
        Index(
            "ix_reconciliation_report_invest_checked",
            "invest_id",
            "checked_at",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    invest_id = Column(Integer, ForeignKey("invest.id"), nullable=False, index=True)
    network = Column(String(20), nullable=False)
    contract_address = Column(String(200), nullable=True)
    treasury_address = Column(String(200), nullable=True)

    available_total = Column(BigInteger, nullable=False, default=0)
    treasury_balance = Column(BigInteger, nullable=True)
    orphaned_positions = Column(Integer, nullable=False, default=0)

    status = Column(String(20), nullable=False)
    details = Column(Text, nullable=True, comment="JSON report: counts and difference")
    checked_at = Column(DateTime, nullable=False, default=_utcnow)


class WalletBalance(Base):
    """Authoritative fiat wallet balance in minor units (EUR cents).

    Every wallet movement updates this row in the same transaction that records
    the movement. Debits are conditional (`balance >= amount`), and the CHECK is
    the last line of defence against a negative balance.
    """

    __tablename__ = "wallet_balance"
    __table_args__ = (
        CheckConstraint("balance >= 0", name="ck_wallet_balance_non_negative"),
    )

    user_id = Column(
        Integer, ForeignKey("users.id"), primary_key=True, nullable=False
    )
    balance = Column(BigInteger, nullable=False, default=0, server_default="0")
    date_modified = Column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )


class ProfitDistributionItem(Base):
    """One investor's computed share inside a staged distribution.

    The amounts are computed once when the distribution is created. Processing
    never recalculates: it walks `pending` items, writes exactly one PROFITS
    movement per item (plus the optional reinvest/withdraw components) and marks
    the item `paid`. A retry skips `paid` items.
    """

    __tablename__ = "profit_distribution_item"
    __table_args__ = (
        UniqueConstraint(
            "distribution_id", "user_id", name="uq_profit_distribution_item_user"
        ),
        CheckConstraint(
            "status IN ('pending', 'paid', 'failed')",
            name="ck_profit_distribution_item_status",
        ),
        CheckConstraint(
            "profit_amount >= 0", name="ck_profit_distribution_item_profit_non_negative"
        ),
        CheckConstraint(
            "reinvest_amount >= 0", name="ck_profit_distribution_item_reinvest_non_negative"
        ),
        CheckConstraint(
            "refund_amount >= 0", name="ck_profit_distribution_item_refund_non_negative"
        ),
        CheckConstraint(
            "profit_amount + reinvest_amount + refund_amount > 0",
            name="ck_profit_distribution_item_has_amount",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    distribution_id = Column(
        Integer, ForeignKey("profit_distribution.id"), nullable=False, index=True
    )
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    profit_amount = Column(BigInteger, nullable=False, default=0)
    reinvest_amount = Column(BigInteger, nullable=False, default=0)
    refund_amount = Column(BigInteger, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="pending")
    date_created = Column(DateTime, nullable=False, default=_utcnow)
    date_modified = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class PasswordResetToken(Base):
    """A single-use, short-lived password reset token.

    Only the SHA-256 hash of the 256-bit token is stored, so a database leak
    does not hand out working reset links. Issuing a new token consumes every
    outstanding one for the same account, and `consumed_at` is written with a
    conditional UPDATE, which is what makes the single use safe under a race.
    """

    __tablename__ = "password_reset_token"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_password_reset_token_hash"),
        CheckConstraint(
            "expires_at > date_created", name="ck_password_reset_token_window"
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    consumed_at = Column(DateTime, nullable=True)
    requested_ip = Column(String(45), nullable=True)
    date_created = Column(DateTime, nullable=False, default=_utcnow)


class SecurityAuditEvent(Base):
    """One security-relevant attempt, appended per occurrence.

    Authentication, password reset and registration record here so a brute
    force or a reset-token reuse is visible after the fact. The account is
    stored as a hash, never as the address itself, and no field may carry a
    password, token or hash of either.
    """

    __tablename__ = "security_audit_event"
    __table_args__ = (
        CheckConstraint(
            "event IN ('login', 'password_reset_request', 'password_reset_confirm', "
            "'registration', 'kyc_submission', 'invest_scope', 'kyc_document_access', "
            "'payment_proof_access', 'user_document_access')",
            name="ck_security_audit_event_type",
        ),
        CheckConstraint(
            "outcome IN ('success', 'failure', 'denied')",
            name="ck_security_audit_event_outcome",
        ),
        Index("ix_security_audit_event_type_created", "event", "date_created"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    event = Column(String(50), nullable=False)
    outcome = Column(String(20), nullable=False)
    account_hash = Column(
        String(64), nullable=True, comment="sha256 of the normalised identifier"
    )
    user_id = Column(Integer, nullable=True, comment="users.id or users_admins.id")
    # What the event acted on, when there is a single identifiable target (for
    # a KYC document read: resource='kyc_document', resource_id=<documents.id>).
    resource = Column(String(50), nullable=True, comment="target entity type")
    resource_id = Column(Integer, nullable=True, comment="target entity id")
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(255), nullable=True)
    request_id = Column(String(64), nullable=True)
    detail = Column(String(120), nullable=True, comment="reason code, never payload")
    date_created = Column(DateTime, nullable=False, default=_utcnow)


class WalletBindingChallenge(Base):
    """Single-use challenge proving control of a wallet before binding it.

    The signed payload is `domain|user_id|wallet|nonce|issued_at|expires_at`.
    The nonce is unique and `consumed_at` makes replay impossible.
    """

    __tablename__ = "wallet_binding_challenge"
    __table_args__ = (
        UniqueConstraint("nonce", name="uq_wallet_binding_challenge_nonce"),
        CheckConstraint(
            "expires_at > issued_at", name="ck_wallet_binding_challenge_window"
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    wallet = Column(String(200), nullable=False)
    domain = Column(String(100), nullable=False)
    nonce = Column(String(64), nullable=False)
    issued_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    consumed_at = Column(DateTime, nullable=True)
    date_created = Column(DateTime, nullable=False, default=_utcnow)
