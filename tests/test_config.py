import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from threadsapi.config import DEFAULT_BASE_URL, LoginConfig, RetryPolicy, ScraperConfig
from threadsapi.exceptions import ConfigError


class ConfigTests(unittest.TestCase):
    def test_default_config_is_valid(self):
        config = ScraperConfig()

        self.assertEqual(config.mode, "anonymous")
        self.assertEqual(config.bootstrap_strategy, "auto")
        self.assertEqual(config.base_url, DEFAULT_BASE_URL)
        self.assertTrue(config.browser_headless)
        self.assertEqual(config.retry.max_retries, 2)

    def test_invalid_mode_raises(self):
        with self.assertRaises(ConfigError):
            ScraperConfig(mode="invalid")

    def test_persist_session_requires_session_path(self):
        with self.assertRaises(ConfigError):
            ScraperConfig(persist_session=True)

    def test_invalid_base_url_raises(self):
        with self.assertRaises(ConfigError):
            ScraperConfig(base_url="threads")

    def test_optional_app_headers_default_to_none(self):
        config = ScraperConfig()

        self.assertIsNone(config.app_id)
        self.assertIsNone(config.asbd_id)

    def test_retry_policy_validation(self):
        with self.assertRaises(ConfigError):
            RetryPolicy(max_retries=-1)

    def test_from_env_maps_fields(self):
        env = {
            "THREADSAPI_CONCURRENT": "5",
            "THREADSAPI_MODE": "authenticated",
            "THREADSAPI_BOOTSTRAP_STRATEGY": "browser",
            "THREADSAPI_SESSION_PATH": "session.json",
            "THREADSAPI_PERSIST_SESSION": "true",
            "THREADSAPI_BROWSER_HEADLESS": "false",
            "THREADSAPI_BASE_URL": "https://threads.example/",
            "THREADSAPI_GRAPHQL_URL": "https://threads.example/graphql/query",
            "THREADSAPI_APP_ID": "123",
            "THREADSAPI_ASBD_ID": "456",
            "THREADSAPI_USER_AGENT": "custom-agent",
            "THREADSAPI_TIMEOUT_SECONDS": "45",
            "THREADSAPI_RETRY_MAX_RETRIES": "4",
            "THREADSAPI_RETRY_BASE_BACKOFF_SECONDS": "2",
            "THREADSAPI_RETRY_MAX_BACKOFF_SECONDS": "9",
            "THREADSAPI_RETRY_JITTER_SECONDS": "0.5",
        }

        with patch.dict(os.environ, env, clear=True):
            config = ScraperConfig.from_env()

        self.assertEqual(config.concurrent, 5)
        self.assertEqual(config.mode, "authenticated")
        self.assertEqual(config.bootstrap_strategy, "browser")
        self.assertEqual(config.session_path, "session.json")
        self.assertTrue(config.persist_session)
        self.assertFalse(config.browser_headless)
        self.assertEqual(config.base_url, "https://threads.example")
        self.assertEqual(config.retry.max_retries, 4)
        self.assertEqual(config.retry.base_backoff_seconds, 2.0)
        self.assertEqual(config.retry.max_backoff_seconds, 9.0)
        self.assertEqual(config.retry.jitter_seconds, 0.5)

    def test_from_yaml_maps_fields(self):
        data = {
            "concurrent": 4,
            "mode": "authenticated",
            "bootstrap_strategy": "http",
            "session_path": "threads-session.json",
            "persist_session": True,
            "browser_headless": False,
            "base_url": "https://threads.example/",
            "graphql_url": "https://threads.example/graphql/query",
            "app_id": "321",
            "asbd_id": "654",
            "user_agent": "yaml-agent",
            "timeout_seconds": 25,
            "retry": {
                "max_retries": 3,
                "base_backoff_seconds": 1.5,
                "max_backoff_seconds": 6,
                "jitter_seconds": 0.25,
            },
        }

        fake_yaml_module = types.SimpleNamespace(safe_load=lambda _text: data)

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.yaml"
            path.write_text("placeholder: true", encoding="utf-8")
            with patch.dict(sys.modules, {"yaml": fake_yaml_module}):
                config = ScraperConfig.from_yaml(path)

        self.assertEqual(config.concurrent, 4)
        self.assertEqual(config.mode, "authenticated")
        self.assertEqual(config.bootstrap_strategy, "http")
        self.assertFalse(config.browser_headless)
        self.assertEqual(config.base_url, "https://threads.example")
        self.assertEqual(config.retry.max_retries, 3)
        self.assertEqual(config.retry.base_backoff_seconds, 1.5)

    def test_from_yaml_rejects_unknown_keys(self):
        fake_yaml_module = types.SimpleNamespace(safe_load=lambda _text: {"unknown": 1})

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.yaml"
            path.write_text("placeholder: true", encoding="utf-8")
            with patch.dict(sys.modules, {"yaml": fake_yaml_module}):
                with self.assertRaises(ConfigError):
                    ScraperConfig.from_yaml(path)

    def test_from_dict_rejects_unknown_keys(self):
        with self.assertRaises(ConfigError):
            ScraperConfig.from_dict({"unknown": 1})

    def test_from_env_invalid_numeric_raises_config_error(self):
        with patch.dict(os.environ, {"THREADSAPI_CONCURRENT": "abc"}, clear=True):
            with self.assertRaises(ConfigError):
                ScraperConfig.from_env()

    def test_from_env_invalid_bool_raises_config_error(self):
        with patch.dict(os.environ, {"THREADSAPI_PERSIST_SESSION": "maybe"}, clear=True):
            with self.assertRaises(ConfigError):
                ScraperConfig.from_env()

    def test_from_yaml_rejects_non_mapping_retry(self):
        fake_yaml_module = types.SimpleNamespace(safe_load=lambda _text: {"retry": "bad"})

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.yaml"
            path.write_text("placeholder: true", encoding="utf-8")
            with patch.dict(sys.modules, {"yaml": fake_yaml_module}):
                with self.assertRaises(ConfigError):
                    ScraperConfig.from_yaml(path)

    def test_config_can_be_passed_to_scraper(self):
        from threadsapi.client import ThreadsScraper

        config = ScraperConfig(concurrent=7, base_url="https://threads.example/")
        scraper = ThreadsScraper(config=config)

        self.assertEqual(scraper.config, config)
        self.assertEqual(scraper.concurrent, 7)
        self.assertEqual(scraper.base_url, "https://threads.example")


    def test_login_config_hides_password_and_code_in_repr(self):
        login = LoginConfig(
            username="alice",
            password="secret-pw",
            two_factor_code="123456",
        )
        text = repr(login)
        self.assertNotIn("secret-pw", text)
        self.assertNotIn("123456", text)
        self.assertIn("alice", text)

    def test_login_config_normalizes_empty_strings(self):
        login = LoginConfig(username="  bob  ", password="  ", two_factor_code="")
        self.assertEqual(login.username, "bob")
        self.assertIsNone(login.password)
        self.assertIsNone(login.two_factor_code)

    def test_login_config_verification_method_default(self):
        login = LoginConfig()
        self.assertEqual(login.verification_method, "3")

        login_empty = LoginConfig(verification_method="  ")
        self.assertEqual(login_empty.verification_method, "3")

    def test_login_config_from_dict_rejects_unknown_keys(self):
        with self.assertRaises(ConfigError):
            LoginConfig.from_dict({"username": "alice", "unknown_field": 1})

    def test_login_config_from_dict_accepts_valid_keys(self):
        login = LoginConfig.from_dict(
            {"username": "alice", "password": "pw", "two_factor_code": "999999", "trust_signal": True}
        )
        self.assertEqual(login.username, "alice")
        self.assertEqual(login.password, "pw")
        self.assertTrue(login.trust_signal)

    def test_auth_strategy_defaults_to_session(self):
        config = ScraperConfig()
        self.assertEqual(config.auth_strategy, "session")

    def test_login_credentials_infer_direct_auth_strategy(self):
        config = ScraperConfig(login=LoginConfig(username="alice", password="pw"))

        self.assertEqual(config.auth_strategy, "direct")
        self.assertEqual(config.mode, "authenticated")

    def test_direct_auth_sets_authenticated_mode(self):
        config = ScraperConfig(
            auth_strategy="direct",
            login=LoginConfig(username="alice", password="pw"),
        )
        self.assertEqual(config.mode, "authenticated")

    def test_direct_auth_requires_login_config(self):
        with self.assertRaises(ConfigError):
            ScraperConfig(auth_strategy="direct", mode="authenticated")

    def test_direct_auth_requires_username_and_password(self):
        with self.assertRaises(ConfigError):
            ScraperConfig(
                auth_strategy="direct",
                mode="authenticated",
                login=LoginConfig(username="alice"),
            )

    def test_direct_auth_valid_config(self):
        config = ScraperConfig(
            auth_strategy="direct",
            mode="authenticated",
            login=LoginConfig(username="alice", password="pw"),
        )
        self.assertEqual(config.auth_strategy, "direct")
        self.assertEqual(config.login.username, "alice")

    def test_invalid_auth_strategy_raises(self):
        with self.assertRaises(ConfigError):
            ScraperConfig(auth_strategy="invalid")

    def test_from_env_maps_auth_strategy_and_login(self):
        env = {
            "THREADSAPI_AUTH_STRATEGY": "direct",
            "THREADSAPI_USERNAME": "bob",
            "THREADSAPI_PASSWORD": "secret",
            "THREADSAPI_2FA_CODE": "123456",
            "THREADSAPI_2FA_VERIFICATION_METHOD": "1",
            "THREADSAPI_TRUST_SIGNAL": "true",
        }

        with patch.dict(os.environ, env, clear=True):
            config = ScraperConfig.from_env()

        self.assertEqual(config.auth_strategy, "direct")
        self.assertIsNotNone(config.login)
        self.assertEqual(config.login.username, "bob")
        self.assertEqual(config.login.password, "secret")
        self.assertEqual(config.login.two_factor_code, "123456")
        self.assertEqual(config.login.verification_method, "1")
        self.assertTrue(config.login.trust_signal)

    def test_from_dict_maps_nested_login(self):
        payload = {
            "auth_strategy": "direct",
            "login": {
                "username": "alice",
                "password": "pw",
            },
        }
        config = ScraperConfig.from_dict(payload)

        self.assertEqual(config.auth_strategy, "direct")
        self.assertIsInstance(config.login, LoginConfig)
        self.assertEqual(config.login.username, "alice")

    def test_from_dict_rejects_non_mapping_login(self):
        with self.assertRaises(ConfigError):
            ScraperConfig.from_dict({"login": "bad"})

    def test_from_yaml_maps_nested_login(self):
        data = {
            "mode": "authenticated",
            "auth_strategy": "direct",
            "login": {
                "username": "eve",
                "password": "pw",
            },
        }
        fake_yaml_module = types.SimpleNamespace(safe_load=lambda _text: data)

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.yaml"
            path.write_text("placeholder: true", encoding="utf-8")
            with patch.dict(sys.modules, {"yaml": fake_yaml_module}):
                config = ScraperConfig.from_yaml(path)

        self.assertEqual(config.auth_strategy, "direct")
        self.assertIsInstance(config.login, LoginConfig)
        self.assertEqual(config.login.username, "eve")

    def test_login_config_from_yaml_rejects_unknown_nested_keys(self):
        data = {"login": {"username": "alice", "unknown_key": 42}}
        fake_yaml_module = types.SimpleNamespace(safe_load=lambda _text: data)

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.yaml"
            path.write_text("placeholder: true", encoding="utf-8")
            with patch.dict(sys.modules, {"yaml": fake_yaml_module}):
                with self.assertRaises(ConfigError):
                    ScraperConfig.from_yaml(path)


if __name__ == "__main__":
    unittest.main()
