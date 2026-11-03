import { operator, sections, titles } from "./legal";
import type { LegalPageName } from "./legal";

const pages: LegalPageName[] = ["privacy", "terms", "credits"];

export function LegalPage({ page }: { page: LegalPageName }) {
  return (
    <main className="legal-page">
      <nav aria-label="Legal pages">
        <a href="/">← Back to the planner</a>
        {pages.map((name) =>
          name === page ? (
            <span key={name} aria-current="page">
              {titles[name]}
            </span>
          ) : (
            <a key={name} href={`/${name}.html`}>
              {titles[name]}
            </a>
          ),
        )}
      </nav>
      <h1>{titles[page]}</h1>
      <p className="legal-effective">Effective {operator.effective}</p>
      {sections(page).map((section) => (
        <section key={section.heading}>
          <h2>{section.heading}</h2>
          {section.paragraphs?.map((text) => (
            <p key={text}>{text}</p>
          ))}
          {section.items && (
            <ul>
              {section.items.map((text) => (
                <li key={text}>{text}</li>
              ))}
            </ul>
          )}
        </section>
      ))}
    </main>
  );
}
