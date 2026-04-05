"""Integration tests for unified model configuration"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from app.core.model_config import ModelConfig
from app.services.llm_service import LLMService
from app.services.asr_service import ASRService


def test_full_integration():
    """Test full configuration flow"""
    print("=" * 60)
    print("Integration Test: Full Configuration Flow")
    print("=" * 60)

    # 1. Load config
    config = ModelConfig()
    print(f"\n1. Config loaded")
    print(f"   LLM provider: {config.get_llm_provider()}")
    print(f"   ASR provider: {config.get_asr_provider()}")

    # 2. Create services
    llm = LLMService(config)
    asr = ASRService(model_config=config)
    print(f"\n2. Services created")
    print(f"   LLM model: {llm.model}")
    print(f"   ASR provider: {asr.provider}")

    # 3. Verify
    assert llm.provider_name == config.get_llm_provider()
    assert asr.provider == config.get_asr_provider()

    print("\n   ✓ Full integration test passed")


def test_provider_switching():
    """Test provider switching"""
    # Save original
    config = ModelConfig()
    original_llm = config.get_llm_provider()
    original_asr = config.get_asr_provider()

    print("\nTesting provider switching...")

    # Test switching if multiple providers available
    full_config = config.get_full_config()

    # LLM switching
    llm_providers = list(full_config.get("llm", {}).get("providers", {}).keys())
    if len(llm_providers) > 1:
        new_provider = [p for p in llm_providers if p != original_llm][0]
        config.set_provider("llm", new_provider)
        assert config.get_llm_provider() == new_provider
        print(f"   LLM switched: {original_llm} -> {new_provider}")

        # Switch back
        config.set_provider("llm", original_llm)
    else:
        print(f"   Only one LLM provider available: {llm_providers}")

    # ASR switching
    asr_providers = list(full_config.get("asr", {}).get("providers", {}).keys())
    if len(asr_providers) > 1:
        new_provider = [p for p in asr_providers if p != original_asr][0]
        config.set_provider("asr", new_provider)
        assert config.get_asr_provider() == new_provider
        print(f"   ASR switched: {original_asr} -> {new_provider}")

        # Switch back
        config.set_provider("asr", original_asr)
    else:
        print(f"   Only one ASR provider available: {asr_providers}")

    print("   ✓ Provider switching works")


def test_models_json_structure():
    """Verify models.json structure"""
    print("\nTesting models.json structure...")

    with open("configs/models.json") as f:
        config = json.load(f)

    # Required sections
    assert "version" in config, "Missing version"
    assert "llm" in config, "Missing llm section"
    assert "asr" in config, "Missing asr section"

    # LLM structure
    llm = config["llm"]
    assert "active_provider" in llm, "Missing llm.active_provider"
    assert "providers" in llm, "Missing llm.providers"

    # ASR structure
    asr = config["asr"]
    assert "active_provider" in asr, "Missing asr.active_provider"
    assert "providers" in asr, "Missing asr.providers"

    print("   ✓ models.json structure is valid")


def test_backward_compatibility():
    """Test backward compatibility"""
    print("\nTesting backward compatibility...")

    # Test LLMService with legacy dict
    legacy_llm_config = {
        "active_provider": "ollama",
        "providers": {
            "ollama": {
                "enabled": True,
                "base_url": "http://localhost:11434/v1",
                "model": "test-model"
            }
        }
    }
    llm = LLMService(legacy_llm_config)
    assert llm.model == "test-model"
    print("   ✓ LLMService backward compatible")

    # Test ASRService with legacy configs
    legacy_system = {"asr": {"provider": "qwen", "qwen": {}}}
    legacy_llm = {"providers": {}}
    asr = ASRService(llm_config=legacy_llm, system_config=legacy_system)
    assert asr.provider == "qwen"
    print("   ✓ ASRService backward compatible")


def test_service_with_different_providers():
    """Test services with different provider configurations"""
    print("\nTesting services with different providers...")

    config = ModelConfig()
    full_config = config.get_full_config()

    # Test LLMService with each available provider
    llm_providers = list(full_config.get("llm", {}).get("providers", {}).keys())
    for provider in llm_providers:
        config.set_provider("llm", provider)
        llm = LLMService(config)
        assert llm.provider_name == provider
        print(f"   ✓ LLMService works with provider: {provider}")

    # Restore original
    original_llm = full_config.get("llm", {}).get("active_provider", "volcano")
    config.set_provider("llm", original_llm)

    # Test ASRService with each available provider
    asr_providers = list(full_config.get("asr", {}).get("providers", {}).keys())
    for provider in asr_providers:
        config.set_provider("asr", provider)
        asr = ASRService(model_config=config)
        assert asr.provider == provider
        print(f"   ✓ ASRService works with provider: {provider}")

    # Restore original
    original_asr = full_config.get("asr", {}).get("active_provider", "volcano")
    config.set_provider("asr", original_asr)


def test_configuration_consistency():
    """Verify configuration consistency across components"""
    print("\nTesting configuration consistency...")

    config = ModelConfig()
    full_config = config.get_full_config()

    # Verify all providers have required fields
    for provider_name, provider_cfg in full_config.get("llm", {}).get("providers", {}).items():
        assert "enabled" in provider_cfg, f"LLM provider {provider_name} missing 'enabled'"
        print(f"   ✓ LLM provider '{provider_name}' has required fields")

    for provider_name, provider_cfg in full_config.get("asr", {}).get("providers", {}).items():
        assert "enabled" in provider_cfg, f"ASR provider {provider_name} missing 'enabled'"
        print(f"   ✓ ASR provider '{provider_name}' has required fields")

    # Verify active providers are valid
    active_llm = config.get_llm_provider()
    active_asr = config.get_asr_provider()

    llm_providers = list(full_config.get("llm", {}).get("providers", {}).keys())
    asr_providers = list(full_config.get("asr", {}).get("providers", {}).keys())

    assert active_llm in llm_providers, f"Active LLM provider '{active_llm}' not in providers list"
    assert active_asr in asr_providers, f"Active ASR provider '{active_asr}' not in providers list"

    print(f"   ✓ Active providers are valid: LLM={active_llm}, ASR={active_asr}")


if __name__ == "__main__":
    test_full_integration()
    test_provider_switching()
    test_models_json_structure()
    test_backward_compatibility()
    test_service_with_different_providers()
    test_configuration_consistency()
    print("\n" + "=" * 60)
    print("All integration tests passed!")
    print("=" * 60)
