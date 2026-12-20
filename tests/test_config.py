from datetime import UTC
from pathlib import Path

import pytest

from civitas import __main__ as entrypoint
from civitas.config import ConfigurationError, load_settings


@pytest.fixture
def env() -> dict[str, str]:
    return {
        "CIVITAS_DATABASE_URL": "postgresql+psycopg://civitas:local-password@db/civitas",
        "CIVITAS_DISCORD_TOKEN": "test-token",
        "CIVITAS_DISCORD_GUILD_ID": "1000",
        "CIVITAS_ALLOWED_USER_IDS": " 12, 34, 12, 18446744073709551615 ",
    }


def test_parses_settings_without_revealing_secrets(env: dict[str, str]) -> None:
    settings = load_settings(env)

    assert settings.guild_id == 1000
    assert settings.allowed_user_ids == {12, 34, (1 << 64) - 1}
    assert "test-token" not in repr(settings)
    assert "local-password" not in repr(settings)


def test_district_growth_uses_optional_increasing_thresholds(env):
    assert load_settings(env).district_rules.client_thresholds == (1, 3, 6)
    env["CIVITAS_TOWER_THRESHOLDS"] = "2, 4, 8"
    rules = load_settings(env).district_rules
    assert [rules.level(n) for n in (0, 1, 2, 4, 8, 15)] == [1, 1, 2, 3, 4, 4]
    for bad in ("1,2", "1,2,3,4", "1,1,4", "-1,3,6", "free,1,2"):
        env["CIVITAS_TOWER_THRESHOLDS"] = bad
        with pytest.raises(ConfigurationError, match="CIVITAS_TOWER_THRESHOLDS"):
            load_settings(env)


def test_city_offset_and_future_terms(env):
    assert load_settings(env).city_utc_offset == 3
    assert load_settings(env).capsule_terms == (1, 2, 3)
    env.update(CIVITAS_CITY_UTC_OFFSET="-6", CIVITAS_CAPSULE_TERMS="1, 4, 7")
    assert load_settings(env).city_utc_offset == -6
    assert load_settings(env).capsule_terms == (1, 4, 7)
    for key, values in (("CIVITAS_CITY_UTC_OFFSET", ("-13", "15", "a")),
                        ("CIVITAS_CAPSULE_TERMS", ("0", "1,1", "2,1", "10", "one"))):
        for value in values:
            with pytest.raises(ConfigurationError, match=key):
                load_settings({**env, key: value})


def test_legacy_admission_seed_is_optional(env: dict[str, str]) -> None:
    del env["CIVITAS_ALLOWED_USER_IDS"]

    assert not load_settings(env).allowed_user_ids


def test_config_cli_checks_settings_without_running_the_bot(env, monkeypatch, capsys) -> None:
    monkeypatch.setattr(entrypoint.os, "environ", env)

    def unexpected_startup(*_args, **_kwargs):
        pytest.fail("Configuration checking must not start the bot or connect to PostgreSQL")

    monkeypatch.setattr(entrypoint, "run_bot", unexpected_startup)
    monkeypatch.setattr(entrypoint, "create_db_engine", unexpected_startup)
    entrypoint.main(["--check-config"])
    assert capsys.readouterr().out.strip() == "Конфигурация Civitas валидна."

    del env["CIVITAS_DISCORD_GUILD_ID"]
    with pytest.raises(SystemExit, match="CIVITAS_DISCORD_GUILD_ID"):
        entrypoint.main(["--check-config"])
    assert capsys.readouterr().out == ""


def test_technical_operators_use_a_separate_explicit_allowlist(env: dict[str, str]) -> None:
    assert not load_settings(env).technical_operator_ids
    env["CIVITAS_TECHNICAL_OPERATOR_IDS"] = "56, 78, 56"
    assert load_settings(env).technical_operator_ids == {56, 78}
    env["CIVITAS_TECHNICAL_OPERATOR_IDS"] = "56, @Technical Admin"
    with pytest.raises(ConfigurationError, match="CIVITAS_TECHNICAL_OPERATOR_IDS"):
        load_settings(env)


@pytest.fixture
def season_one_env(env: dict[str, str]) -> dict[str, str]:
    env.update(
        CIVITAS_NPC_REVIEWER_IDS="12",
        CIVITAS_NPC_COOLDOWN_MINUTES="30",
        CIVITAS_COMPANY_LIMIT="3",
        CIVITAS_MARKET_ARBITER_IDS="12",
        CIVITAS_ASSET_ISSUER_IDS="12",
        CIVITAS_ASSET_RESALE_TAX_BP="999",
        CIVITAS_ELECTION_COMMISSIONER_IDS="12,34",
        CIVITAS_ELECTION_POLL_HOSTS="poll.example.test",
        CIVITAS_TREASURY_INITIATOR_IDS="12",
        CIVITAS_TREASURY_APPROVER_IDS="34",
    )
    profile = Path(__file__).resolve().parents[1] / "config" / "season1.env"
    env.update(line.split("=", 1) for line in profile.read_text(encoding="utf-8").splitlines() if "=" in line)
    return env


def test_season_one_profile_loads_approved_values_and_elected_treasury(season_one_env: dict[str, str]) -> None:
    settings = load_settings(season_one_env)

    assert (settings.wallet.starter_grant, settings.wallet.treasury_genesis, settings.wallet.currency_symbol) == (250, 8000, "₵")
    assert (settings.market.company_fee, settings.market.sales_tax_basis_points) == (150, 1000)
    assert settings.market.company_limit_per_owner == 1
    assert settings.market.arbiter_ids == {12}
    assert settings.asset_issuer_ids == {12}
    assert settings.asset_resale_tax_bp == 200
    assert settings.jobs.reviewer_ids == {12}
    assert (settings.jobs.budget_weekly_limit, settings.jobs.npc_weekly_limit, settings.jobs.personal_weekly_limit) == (800, 300, 100)
    assert (settings.jobs.reward_min, settings.jobs.reward_max, settings.jobs.budget_timezone) == (10, 40, UTC)
    assert settings.jobs.cooldown_minutes == 0
    assert settings.treasury.elected_authority
    assert (settings.treasury.contract_weekly_limit, settings.treasury.budget_timezone) == (250, UTC)
    assert not settings.treasury.initiator_ids and not settings.treasury.approver_ids
    government = settings.government
    assert government is not None
    assert government.commissioner_ids == {12, 34}
    assert (government.min_eligible, government.parliament_seats, government.term_days) == (10, 3, 28)
    assert len(settings.allowed_user_ids) < government.min_eligible
    assert (government.voting_hours, government.quorum_bp, government.quorum_min, government.extension_hours) == (48, 4000, 4, 24)


def test_court_rehearsal_profile_overrides_elections_and_preserves_economy(season_one_env):
    season = load_settings(season_one_env)
    profile = Path(__file__).resolve().parents[1] / "config" / "rehearsal-court.env"
    season_one_env.update(line.split("=", 1) for line in profile.read_text(encoding="utf-8").splitlines() if "=" in line)
    rehearsal = load_settings(season_one_env)

    assert rehearsal.track_membership
    assert rehearsal.wallet == season.wallet
    assert rehearsal.jobs == season.jobs
    assert rehearsal.market == season.market
    assert rehearsal.treasury == season.treasury
    government = rehearsal.government
    assert government is not None
    assert (government.min_eligible, government.parliament_seats) == (7, 2)
    assert (government.voting_hours, government.extension_hours) == (1, 1)
    assert (government.quorum_bp, government.quorum_min, government.term_days) == (4000, 2, 28)


@pytest.mark.parametrize(("key", "value"), [
    ("CIVITAS_MARKET_ARBITER_IDS", ""),
    ("CIVITAS_ASSET_ISSUER_IDS", ""),
    ("CIVITAS_NPC_REVIEWER_IDS", ""),
    ("CIVITAS_ELECTION_COMMISSIONER_IDS", ""),
    ("CIVITAS_ELECTION_COMMISSIONER_IDS", "12"),
])
@pytest.mark.parametrize("args", [[], ["--check-config"]], ids=["startup", "config-check"])
def test_season_one_checks_staff_configuration_before_startup(season_one_env, monkeypatch, args, key, value) -> None:
    season_one_env[key] = value
    monkeypatch.setattr(entrypoint.os, "environ", season_one_env)

    def unexpected_startup(*_args, **_kwargs):
        pytest.fail("Invalid season configuration must be rejected before starting the bot or opening the database")

    monkeypatch.setattr(entrypoint, "run_bot", unexpected_startup)
    monkeypatch.setattr(entrypoint, "create_db_engine", unexpected_startup)
    with pytest.raises(SystemExit, match=key):
        entrypoint.main(args)


def test_season_one_can_start_with_no_legacy_admission_list(season_one_env):
    del season_one_env["CIVITAS_ALLOWED_USER_IDS"]
    settings = load_settings(season_one_env)
    assert settings.allowed_user_ids == frozenset()
    assert settings.government is not None


def test_citizen_role_is_optional_and_accepts_a_snowflake(env: dict[str, str]) -> None:
    assert load_settings(env).citizen_role_id is None
    env["CIVITAS_CITIZEN_ROLE_ID"] = "2000"

    assert load_settings(env).citizen_role_id == 2000


def test_wallet_requires_explicit_initial_amounts(env: dict[str, str]) -> None:
    assert load_settings(env).wallet is None
    env["CIVITAS_STARTER_GRANT"] = "250"
    with pytest.raises(ConfigurationError, match="CIVITAS_TREASURY_GENESIS"):
        load_settings(env)

    env["CIVITAS_TREASURY_GENESIS"] = "8000"
    wallet = load_settings(env).wallet
    assert wallet is not None
    assert (wallet.starter_grant, wallet.treasury_genesis, wallet.currency_symbol) == (250, 8000, "₵")


def test_jobs_are_opt_in_and_use_validated_budget_settings(env: dict[str, str]) -> None:
    assert load_settings(env).jobs is None
    env.update(
        CIVITAS_NPC_REVIEWER_IDS="12,34",
        CIVITAS_BUDGET_WEEKLY_LIMIT="800",
        CIVITAS_NPC_WEEKLY_LIMIT="300",
        CIVITAS_NPC_PERSONAL_WEEKLY_LIMIT="100",
        CIVITAS_NPC_REWARD_MIN="10",
        CIVITAS_NPC_REWARD_MAX="40",
    )
    with pytest.raises(ConfigurationError, match="CIVITAS_TREASURY_GENESIS"):
        load_settings(env)

    env.update(CIVITAS_STARTER_GRANT="250", CIVITAS_TREASURY_GENESIS="8000")
    jobs = load_settings(env).jobs
    assert jobs is not None
    assert jobs.reviewer_ids == {12, 34}
    assert (jobs.budget_weekly_limit, jobs.npc_weekly_limit, jobs.personal_weekly_limit) == (800, 300, 100)
    assert jobs.budget_timezone is UTC

    env["CIVITAS_NPC_REWARD_MAX"] = "9"
    with pytest.raises(ConfigurationError, match="лимитов NPC"):
        load_settings(env)


def test_market_rules_are_explicit_and_require_the_wallet(env: dict[str, str]) -> None:
    assert load_settings(env).market is None
    env.update(CIVITAS_COMPANY_FEE="150", CIVITAS_COMPANY_LIMIT="1", CIVITAS_SALES_TAX_BP="1000")
    with pytest.raises(ConfigurationError, match="CIVITAS_STARTER_GRANT"):
        load_settings(env)

    env.update(CIVITAS_STARTER_GRANT="250", CIVITAS_TREASURY_GENESIS="8000")
    assert not load_settings(env).market.arbiter_ids
    env["CIVITAS_MARKET_ARBITER_IDS"] = "12"
    market = load_settings(env).market
    assert market is not None
    assert (market.company_fee, market.company_limit_per_owner, market.sales_tax_basis_points) == (150, 1, 1000)
    assert market.arbiter_ids == {12}

    env["CIVITAS_SALES_TAX_BP"] = "10001"
    with pytest.raises(ConfigurationError, match="CIVITAS_SALES_TAX_BP"):
        load_settings(env)


def test_state_asset_issuers_are_explicit_and_require_the_wallet(env: dict[str, str]) -> None:
    assert load_settings(env).asset_issuer_ids == frozenset()
    env["CIVITAS_ASSET_ISSUER_IDS"] = " 12, 34 "
    with pytest.raises(ConfigurationError, match="CIVITAS_STARTER_GRANT"):
        load_settings(env)

    env.update(CIVITAS_STARTER_GRANT="250", CIVITAS_TREASURY_GENESIS="8000")
    assert load_settings(env).asset_issuer_ids == {12, 34}


def test_resale_rate_is_optional_and_distinguishes_zero_from_disabled(env: dict[str, str]) -> None:
    assert load_settings(env).asset_resale_tax_bp is None
    env["CIVITAS_ASSET_RESALE_TAX_BP"] = "0"
    with pytest.raises(ConfigurationError, match="CIVITAS_STARTER_GRANT"):
        load_settings(env)

    env.update(CIVITAS_STARTER_GRANT="250", CIVITAS_TREASURY_GENESIS="8000")
    assert load_settings(env).asset_resale_tax_bp == 0
    env["CIVITAS_ASSET_RESALE_TAX_BP"] = "9999"
    assert load_settings(env).asset_resale_tax_bp == 9999
    for invalid in ("-1", "2%", "10000"):
        env["CIVITAS_ASSET_RESALE_TAX_BP"] = invalid
        with pytest.raises(ConfigurationError, match="CIVITAS_ASSET_RESALE_TAX_BP"):
            load_settings(env)


def test_state_contracts_share_budget_settings_without_enabling_npc(env: dict[str, str]) -> None:
    env.update(
        CIVITAS_TREASURY_INITIATOR_IDS="12",
        CIVITAS_TREASURY_APPROVER_IDS="34",
        CIVITAS_BUDGET_WEEKLY_LIMIT="800",
        CIVITAS_CONTRACT_WEEKLY_LIMIT="250",
    )
    with pytest.raises(ConfigurationError, match="CIVITAS_STARTER_GRANT"):
        load_settings(env)
    env.update(CIVITAS_STARTER_GRANT="250", CIVITAS_TREASURY_GENESIS="8000")
    settings = load_settings(env)
    assert settings.jobs is None
    treasury = settings.treasury
    assert treasury is not None
    assert treasury.initiator_ids == {12} and treasury.approver_ids == {34}
    assert (treasury.budget_weekly_limit, treasury.contract_weekly_limit) == (800, 250)
    env["CIVITAS_CONTRACT_WEEKLY_LIMIT"] = "801"
    with pytest.raises(ConfigurationError, match="CIVITAS_CONTRACT_WEEKLY_LIMIT"):
        load_settings(env)


def test_report_publication_accepts_a_channel_snowflake_and_uses_budget_timezone(env: dict[str, str]) -> None:
    assert load_settings(env).treasury_report_channel_id is None
    env.update(CIVITAS_TREASURY_REPORT_CHANNEL_ID="18446744073709551615", CIVITAS_BUDGET_TIMEZONE="Europe/Moscow")
    settings = load_settings(env)
    assert settings.treasury_report_channel_id == 18446744073709551615
    assert str(settings.report_timezone) == "Europe/Moscow"
    env["CIVITAS_TREASURY_REPORT_CHANNEL_ID"] = "#budget"
    with pytest.raises(ConfigurationError, match="CIVITAS_TREASURY_REPORT_CHANNEL_ID"):
        load_settings(env)


def test_election_settings_and_elected_treasury_are_opt_in(env: dict[str, str]) -> None:
    assert load_settings(env).government is None
    env.update(
        CIVITAS_STARTER_GRANT="250", CIVITAS_TREASURY_GENESIS="8000", CIVITAS_BUDGET_WEEKLY_LIMIT="800",
        CIVITAS_CONTRACT_WEEKLY_LIMIT="250", CIVITAS_ELECTED_TREASURY="true",
    )
    with pytest.raises(ConfigurationError, match="CIVITAS_ELECTED_TREASURY"):
        load_settings(env)

    env.update(CIVITAS_ELECTION_COMMISSIONER_IDS="12,34", CIVITAS_ELECTION_POLL_HOSTS="discord.com, Example.org")
    settings = load_settings(env)
    assert settings.government is not None and settings.government.poll_hosts == {"discord.com", "example.org"}
    assert settings.government.min_eligible == 10
    assert settings.treasury is not None and settings.treasury.elected_authority
    assert not settings.treasury.initiator_ids and not settings.treasury.approver_ids

    env.update(CIVITAS_PRESIDENT_ROLE_ID="2001", CIVITAS_PARLIAMENT_ROLE_ID="2001")
    with pytest.raises(ConfigurationError, match="отдельные ID"):
        load_settings(env)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CIVITAS_DISCORD_GUILD_ID", "0"),
        ("CIVITAS_DISCORD_GUILD_ID", "18446744073709551616"),
        ("CIVITAS_DISCORD_TOKEN", ""),
        ("CIVITAS_ALLOWED_USER_IDS", "12,,34"),
        ("CIVITAS_CITIZEN_ROLE_ID", "Citizen"),
        ("CIVITAS_CITIZEN_ROLE_ID", "1000"),
        ("CIVITAS_STARTER_GRANT", "-1"),
        ("CIVITAS_STARTER_GRANT", "9223372036854775808"),
        ("CIVITAS_DATABASE_URL", "postgresql+psycopg://localhost"),
        ("CIVITAS_DATABASE_URL", "sqlite:///civitas.db"),
    ],
)
def test_invalid_setting_names_variable(env: dict[str, str], name: str, value: str) -> None:
    env[name] = value

    with pytest.raises(ConfigurationError, match=name):
        load_settings(env)


def test_market_profile(env):
    rules = load_settings(env).dice_rules
    assert rules.rewards == (1, 2, 3, 5)
    assert rules.group_targets == (7, 11, 10, 9)
    env.update(CIVITAS_D20_DROPS="25,50", CIVITAS_D20_BOOST_HOURS="6", CIVITAS_D20_REWARDS="2,4,8,12")
    rules = load_settings(env).dice_rules
    assert rules.rewards == (2, 4, 8, 12) and rules.drop_percent == (25, 50) and rules.boost_hours == 6
    for field, value in [("DROPS", "10,110"), ("GROUP_TARGETS", "7,11"), ("REWARDS", "1,1,3,5"),
                         ("BOOST_HOURS", "0")]:
        with pytest.raises(ConfigurationError):
            load_settings({**env, f"CIVITAS_D20_{field}": value})
