import unittest

from backup.sources import extract_sources

README = """# Title

## Donate

- https://www.paypal.com/donate/?hosted_button_id=X

## Password Cracking

### Hashcat

Advanced password recovery (see https://example.org/inline).

- GitHub: https://github.com/hashcat/hashcat
- Official site: https://hashcat.net/hashcat/
- Topics: cracking, gpu

### evil-ssdp

- https://github.com/initstring/evil-ssdp.git
- https://gitlab.com/parrotsec/packages/evil-ssdp

## Web Security

### Hashcat mirror

- GitHub mirror: https://github.com/Hashcat/Hashcat/tree/master/src#readme
- Gist: https://gist.github.com/h4x0r-dz/be69c7533075ab0d3f0c9b97f7c93a59

### Org only

- GitHub: https://github.com/mobilehackinglab
- Topics: https://github.com/topics/security
"""


MARKDOWN = """## Scanning

### A

- GitHub: [https://github.com/drtychai/wordlists](https://github.com/drtychai/wordlists)

### B

- GitHub: [**screetsec/TheFatRat**](https://github.com/screetsec/TheFatRat)

### C

- [https://github.com/ffuf/ffuf](https://github.com/ffuf/ffuf)
- Docs: [site](https://example.org/docs/)
"""


class MarkdownLinkTest(unittest.TestCase):
    def test_markdown_link_lines_are_sources(self):
        sources = {s.url: s.name for s in extract_sources(MARKDOWN)}
        self.assertEqual(
            sources,
            {
                "https://github.com/drtychai/wordlists": "A",
                "https://github.com/screetsec/thefatrat": "B",
                "https://github.com/ffuf/ffuf": "C",
                "https://example.org/docs": "C",
            },
        )


class ExtractSourcesTest(unittest.TestCase):
    def setUp(self):
        self.sources = {s.url: s for s in extract_sources(README)}

    def test_yields_unique_normalized_urls_with_kind_name_section(self):
        self.assertEqual(
            sorted(self.sources),
            [
                "https://gist.github.com/h4x0r-dz/be69c7533075ab0d3f0c9b97f7c93a59",
                "https://github.com/hashcat/hashcat",
                "https://github.com/initstring/evil-ssdp",
                "https://hashcat.net/hashcat",
            ],
        )
        hashcat = self.sources["https://github.com/hashcat/hashcat"]
        self.assertEqual((hashcat.kind, hashcat.name, hashcat.section), ("github_repo", "Hashcat", "Password Cracking"))
        self.assertEqual(self.sources["https://hashcat.net/hashcat"].kind, "web")
        gist = self.sources["https://gist.github.com/h4x0r-dz/be69c7533075ab0d3f0c9b97f7c93a59"]
        self.assertEqual((gist.kind, gist.section), ("gist", "Web Security"))

    def test_excludes_donate_parrotsec_packages_inline_and_non_repo_github(self):
        joined = " ".join(self.sources)
        for excluded in ("paypal", "parrotsec", "example.org", "mobilehackinglab", "topics"):
            self.assertNotIn(excluded, joined)


if __name__ == "__main__":
    unittest.main()
