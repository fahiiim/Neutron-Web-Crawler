const SECTIONS = [
  {
    title: "What the server keeps",
    text: "There are no user accounts or search profiles. Search terms are counted together to show popular searches. Nothing that identifies you or your visit is stored with them.",
  },
  {
    title: "What other services see",
    text: "When Neutron reads live pages, its server may send your search text to public search providers. They see Neutron's server, not your browser. The companies that host Neutron may keep technical logs under their own policies.",
  },
  {
    title: "What stays in your browser",
    text: "Recent searches, saved pages with your notes, and the server address you choose are kept in this browser. Search results are kept until you close the tab. Clearing this site's data in your browser removes all of it.",
  },
  {
    title: "Cookies and trackers",
    text: "Neutron sets no tracking cookies and uses no advertising identifiers.",
  },
];

export function PrivacyView() {
  return (
    <main className="page">
      <h1 className="page-title">Privacy</h1>
      <dl className="mt-10 md:mt-14 border-t border-g-light">
        {SECTIONS.map((section) => (
          <div key={section.title} className="grid md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-x-12 gap-y-3 py-8 border-b border-g-light">
            <dt className="section-title">{section.title}</dt>
            <dd className="max-w-2xl text-lg text-g-dark tracking-tight">{section.text}</dd>
          </div>
        ))}
      </dl>
    </main>
  );
}
