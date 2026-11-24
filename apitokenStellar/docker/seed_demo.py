"""Create demo invests so the per-invest governance console can be exercised.

`seed_admin.py` only creates the back-office user. The governance console at
`/governor/:investId` needs invests with a deployed LunarXY contract address, so
this script adds three fixed rows:

  - one deployed invest with the LunarXY contract that actually exists on
    testnet, so the console can read real admins and threshold;
  - one invest with no contract, to check the "not deployed" message;
  - one deployed invest pointing at a contract that does not exist on testnet,
    to prove state is read per invest and not from a single global contract.

Idempotent: rows are matched by slug, so re-running only fills in what is
missing. Run with `python -m docker.seed_demo`.
"""

import sys
from datetime import datetime, timedelta, timezone

from api.v1.database import SessionLocal, engine
from api.v1.models import models_blockchain, models_governor, models_invest, models_user
from stellar_sdk import Keypair as StellarKeypair

DEPLOYED = 2

# (slug, name, contract_address, deploy_state)
DEMO_INVESTS = [
    (
        "demo-governance-live",
        "Demo Governance (live contract)",
        "CDJVN7KLLHC32UQKLYGKUARDTCWOW4NDETIE3M7BBUONHABZEVCK3GJ2",
        DEPLOYED,
    ),
    (
        "demo-governance-not-deployed",
        "Demo Governance (not deployed)",
        None,
        0,
    ),
    (
        "demo-governance-unknown-contract",
        "Demo Governance (unknown contract)",
        "CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA",
        DEPLOYED,
    ),
]


def main() -> int:
    for module in (models_invest, models_blockchain, models_user, models_governor):
        module.Base.metadata.create_all(bind=engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db = SessionLocal()
    created = 0
    try:
        for slug, name, contract_address, deploy_state in DEMO_INVESTS:
            existing = (
                db.query(models_invest.Invest)
                .filter(models_invest.Invest.slug == slug)
                .first()
            )
            if existing:
                print(f"invest '{slug}' already exists, nothing to do")
                continue

            invest = models_invest.Invest(
                slug=slug,
                name=name,
                title=name,
                summary="Demo project seeded for local development.",
                description="Demo project seeded for local development.",
                file="demo.png",
                file_top="demo_top.png",
                risk=1,
                is_draft=False,
                contract_address=contract_address,
                deploy_state=deploy_state,
            )
            db.add(invest)
            db.flush()

            # The invest payload resolves its round from the phases, and only a
            # phase whose window contains "now" counts as current, so the demo
            # phase opens yesterday and closes in a month.
            #
            # `mint_pk` is no longer what signs user mints: the contract stores a
            # single SignerKey and the backend signs with the per-invest
            # `invest.sign_secret`, which only exists once a contract is
            # deployed. These demo phases predate that, so the column is still
            # populated the way `invest_phases` does it, to keep the phase shape
            # realistic.
            mint_keypair = StellarKeypair.random()
            db.add(
                models_invest.InvestMintPhases(
                    invest_id=invest.id,
                    phase="Fase 1",
                    create_active=True,
                    max_tokens=1000,
                    price_fiat=10,
                    symbol_fiat="EUR",
                    date_start=now - timedelta(days=1),
                    date_end=now + timedelta(days=30),
                    mint_address=mint_keypair.public_key,
                    mint_pk=mint_keypair.secret,
                )
            )

            # Payment token for the purchase flow. `invest_phases` seeds this row
            # on the API path; writing the phase directly here means seeding it
            # too. 'native' marks XLM, which the backend resolves to its Stellar
            # Asset Contract address before signing.
            db.add(
                models_invest.InvestMintERC20Tokens(
                    invest_id=invest.id,
                    token_symbol="XLM",
                    token_address="native",
                    token_decimals=7,
                )
            )
            created += 1
            print(f"invest '{slug}' created (id={invest.id})")

        db.commit()
        print(f"done: {created} invest(s) created")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
