# Neutron Privacy Policy

**Effective date:** November 2026
**Project:** Neutron Web Search and Crawler

Neutron has no user accounts and does not build personal search profiles. Search terms are still processed by the service, and aggregate query counts are stored to power public trending topics. This policy describes that data flow plainly.

## Information Neutron stores

### Service database

- **Public web index:** Neutron stores pages and metadata fetched from public websites, including their URLs, titles, text, and crawl timestamps.
- **Trending topics:** Search terms and aggregate frequency counts are stored in `hot_topics`. The application does not attach a user, session, or per-search timestamp to these rows. These terms are used to show public trending topics and guide crawl freshness.
- **Operational logs:** The hosting and database providers may process request or service logs under their own policies. Neutron does not use those logs to build a search profile.

When live discovery is needed, Neutron sends the query from its server to public search and discovery providers. Those providers receive the query text and apply their own privacy policies. The browser connects to Neutron; its IP address is not sent as the source IP to the websites Neutron fetches.

## Information stored in your browser

- The current React interface keeps up to eight recent queries in `localStorage`; the older fallback page can keep up to twenty.
- Saved pages are kept in `localStorage` on that browser, up to 500 entries.
- The optional API base URL override is kept in `localStorage` if you set one.
- A short-lived search response cache is kept in `sessionStorage` and expires after five minutes.

These browser entries can be removed through the app where available or by clearing the site’s storage in your browser. Neutron does not set tracking cookies or use advertising identifiers.
The older fallback search page also stores its theme preference in `localStorage`.

## External resources

The React interface loads its typefaces from Google Fonts. The older Space fallback page can also load Tailwind CSS, Markdown rendering, sanitization, and syntax-highlighting libraries from public CDNs. Those providers may receive routine connection information when your browser requests these assets.

## Transparency

Neutron is open source. The application code and database schema are available in the [GitHub repository](https://github.com/fahiiim/Neutron-Web-Crawler).
