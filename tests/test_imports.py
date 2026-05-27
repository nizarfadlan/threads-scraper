import unittest


class PublicImportTests(unittest.TestCase):
    def test_public_import_resolves_client_scraper_class(self):
        from threadsapi import ThreadsScraper as PublicScraper
        from threadsapi.client import ThreadsScraper as ClientScraper

        self.assertIs(PublicScraper, ClientScraper)

    def test_public_import_exports_config_types(self):
        from threadsapi import RetryPolicy, ScraperConfig
        from threadsapi.config import RetryPolicy as ConfigRetryPolicy
        from threadsapi.config import ScraperConfig as ConfigScraperConfig

        self.assertIs(ScraperConfig, ConfigScraperConfig)
        self.assertIs(RetryPolicy, ConfigRetryPolicy)

    def test_public_import_exports_exception_types(self):
        from threadsapi import GraphQLDecodeError, TransportError
        from threadsapi.exceptions import GraphQLDecodeError as ModuleGraphQLDecodeError
        from threadsapi.exceptions import TransportError as ModuleTransportError

        self.assertIs(GraphQLDecodeError, ModuleGraphQLDecodeError)
        self.assertIs(TransportError, ModuleTransportError)

    def test_parsers_module_exports_search_parser(self):
        from threadsapi.parsers import parse_search_accounts

        self.assertTrue(callable(parse_search_accounts))


if __name__ == "__main__":
    unittest.main()
