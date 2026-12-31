"""Unit tests untuk konstanta, basket resolver, dan validasi konfigurasi mode Outlook."""

from __future__ import annotations

import pytest

from smc_prompt import config as cfg
from smc_prompt.errors import ConfigError
from smc_prompt.pipeline import prepare_plan
from smc_prompt.request import RunRequest


def test_resolve_outlook_target_four_baskets() -> None:
    crypto = cfg.resolve_outlook_target("crypto")
    assert crypto.label == "CRYPTO"
    assert crypto.symbols == ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    assert crypto.asset_class == "CRYPTO_PERP"
    assert crypto.resolved_provider == cfg.PROVIDER_BINANCE
    assert crypto.flowstate_mcp_hint == "OPTIONAL"
    assert crypto.is_basket is True

    fx = cfg.resolve_outlook_target("FX")
    assert fx.label == "FX"
    assert fx.symbols == ("EURUSD", "GBPUSD", "USDCHF")
    assert fx.asset_class == "FX"
    assert fx.resolved_provider == cfg.PROVIDER_BITUNIX_CFD
    assert fx.flowstate_mcp_hint == "NONE"

    metals = cfg.resolve_outlook_target("metals")
    assert metals.label == "METALS"
    assert metals.symbols == ("XAUUSD", "XAGUSD")
    assert metals.asset_class == "METALS"
    assert metals.resolved_provider == cfg.PROVIDER_BITUNIX_CFD
    assert metals.flowstate_mcp_hint == "NONE"

    indices = cfg.resolve_outlook_target("indices")
    assert indices.label == "INDICES"
    assert indices.symbols == ("NAS100", "US500", "US30")
    assert indices.asset_class == "INDICES"
    assert indices.resolved_provider == cfg.PROVIDER_BITUNIX_CFD
    assert indices.flowstate_mcp_hint == "NONE"


def test_resolve_outlook_target_single_and_custom_dedup() -> None:
    single_crypto = cfg.resolve_outlook_target("btcusdt")
    assert single_crypto.label == "BTCUSDT"
    assert single_crypto.symbols == ("BTCUSDT",)
    assert single_crypto.asset_class == "CRYPTO_PERP"
    assert single_crypto.resolved_provider == cfg.PROVIDER_BINANCE
    assert single_crypto.flowstate_mcp_hint == "OPTIONAL"
    assert single_crypto.is_basket is False

    custom = cfg.resolve_outlook_target(" btcusdt, ethusdt , BTCUSDT, solusdt ")
    assert custom.label == "CUSTOM"
    assert custom.symbols == ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    assert custom.asset_class == "CRYPTO_PERP"

    single_gold = cfg.resolve_outlook_target("XAUUSD")
    assert single_gold.asset_class == "METALS"
    assert single_gold.resolved_provider == cfg.PROVIDER_BITUNIX_CFD
    assert single_gold.flowstate_mcp_hint == "NONE"

    explicit_prov = cfg.resolve_outlook_target("fx", explicit_provider=cfg.PROVIDER_MT5)
    assert explicit_prov.resolved_provider == cfg.PROVIDER_MT5
    assert explicit_prov.flowstate_mcp_hint == "NONE"


def test_resolve_outlook_target_rejects_empty_and_over_max() -> None:
    with pytest.raises(ConfigError, match="wajib diisi"):
        cfg.resolve_outlook_target("")

    with pytest.raises(ConfigError, match="maksimal mendukung 5 simbol"):
        cfg.resolve_outlook_target("BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,AVAXUSDT,DOGEUSDT")


def test_outlook_plan_defaults_prompt_mode_and_rejects_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(cfg.ENV_PROMPT_MODE, raising=False)
    plan_default = prepare_plan(RunRequest(symbol="crypto", outlook=True))
    assert plan_default.config.prompt_mode == cfg.PROMPT_MODE_PAYLOAD_ONLY
    assert plan_default.config.htf_interval == "1d"
    assert plan_default.config.mtf_interval == "1h"
    assert plan_default.config.htf_render_candles == cfg.OUTLOOK_HTF_RENDER_CANDLES
    assert plan_default.config.mtf_render_candles == cfg.OUTLOOK_MTF_RENDER_CANDLES
    assert plan_default.request.effective_mode == "outlook"

    # Env SMC_PROMPT_MODE=full tetap diarahkan ke payload-only pada mode Outlook.
    monkeypatch.setenv(cfg.ENV_PROMPT_MODE, "full")
    plan_env_full = prepare_plan(RunRequest(symbol="fx", outlook=True, horizon="weekly"))
    assert plan_env_full.config.prompt_mode == cfg.PROMPT_MODE_PAYLOAD_ONLY
    assert plan_env_full.config.htf_interval == "1w"
    assert plan_env_full.config.mtf_interval == "1d"
    assert plan_env_full.config.provider == cfg.PROVIDER_BITUNIX_CFD

    # Opsi compact diterima.
    plan_compact = prepare_plan(
        RunRequest(symbol="BTCUSDT", outlook=True, prompt_mode="compact")
    )
    assert plan_compact.config.prompt_mode == cfg.PROMPT_MODE_COMPACT

    # Flag eksplisit --prompt-mode full ditolak tegas.
    with pytest.raises(ConfigError, match="payload-only"):
        prepare_plan(RunRequest(symbol="crypto", outlook=True, prompt_mode="full"))


def test_outlook_plan_override_intervals_and_exclusivity() -> None:
    plan_override = prepare_plan(
        RunRequest(
            symbol="crypto",
            outlook=True,
            horizon="daily",
            htf_interval="4h",
            mtf_interval="30m",
        )
    )
    assert plan_override.config.htf_interval == "4h"
    assert plan_override.config.mtf_interval == "30m"

    with pytest.raises(ConfigError, match="harus berbeda"):
        prepare_plan(
            RunRequest(
                symbol="crypto",
                outlook=True,
                htf_interval="4h",
                mtf_interval="4h",
            )
        )

    with pytest.raises(ConfigError, match="Cannot combine --outlook"):
        prepare_plan(RunRequest(symbol="BTCUSDT", outlook=True, validate_setup=True))

    with pytest.raises(ConfigError, match="Cannot combine --outlook"):
        prepare_plan(RunRequest(symbol="BTCUSDT", outlook=True, candles_only=True))

    with pytest.raises(ConfigError, match="--outlook-state"):
        prepare_plan(
            RunRequest(symbol="BTCUSDT", outlook=False, outlook_state="state/btc.json")
        )
