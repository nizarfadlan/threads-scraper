import unittest


class PublicImportTests(unittest.TestCase):
    def test_public_import_resolves_client_scraper_class(self):
        from threadsapi import ThreadsScraper as PublicScraper
        from threadsapi.client import ThreadsScraper as ClientScraper

        self.assertIs(PublicScraper, ClientScraper)

    def test_public_import_exports_config_types(self):
        from threadsapi import LoginConfig, RetryPolicy, ScraperConfig, TwoFactorChallenge
        from threadsapi.config import LoginConfig as ConfigLoginConfig
        from threadsapi.config import RetryPolicy as ConfigRetryPolicy
        from threadsapi.config import ScraperConfig as ConfigScraperConfig
        from threadsapi.web_auth import TwoFactorChallenge as WebAuthChallenge

        self.assertIs(ScraperConfig, ConfigScraperConfig)
        self.assertIs(RetryPolicy, ConfigRetryPolicy)
        self.assertIs(LoginConfig, ConfigLoginConfig)
        self.assertIs(TwoFactorChallenge, WebAuthChallenge)

    def test_public_import_exports_exception_types(self):
        from threadsapi import (
            AuthenticationError,
            GraphQLDecodeError,
            InvalidCredentialsError,
            PasswordEncryptionUnavailable,
            TransportError,
            TwoFactorError,
            TwoFactorRequired,
        )
        from threadsapi.exceptions import AuthenticationError as ModuleAuthError
        from threadsapi.exceptions import GraphQLDecodeError as ModuleGraphQLDecodeError
        from threadsapi.exceptions import InvalidCredentialsError as ModuleInvalidCredError
        from threadsapi.exceptions import PasswordEncryptionUnavailable as ModulePWUnavailable
        from threadsapi.exceptions import TransportError as ModuleTransportError
        from threadsapi.exceptions import TwoFactorError as ModuleTwoFactorError
        from threadsapi.exceptions import TwoFactorRequired as ModuleTwoFactorRequired

        self.assertIs(AuthenticationError, ModuleAuthError)
        self.assertIs(InvalidCredentialsError, ModuleInvalidCredError)
        self.assertIs(PasswordEncryptionUnavailable, ModulePWUnavailable)
        self.assertIs(TwoFactorRequired, ModuleTwoFactorRequired)
        self.assertIs(TwoFactorError, ModuleTwoFactorError)
        self.assertIs(GraphQLDecodeError, ModuleGraphQLDecodeError)
        self.assertIs(TransportError, ModuleTransportError)

    def test_parsers_module_exports_search_parser(self):
        from threadsapi.parsers import parse_search_accounts

        self.assertTrue(callable(parse_search_accounts))


if __name__ == "__main__":
    unittest.main()
