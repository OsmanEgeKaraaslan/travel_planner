import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import type { Citation, Place } from "./types";
import { safeUrl } from "./model";
import { Icon } from "./Icon";
export function Link({
  href,
  children,
}: {
  href: unknown;
  children: ReactNode;
}) {
  const url = safeUrl(href);
  return url ? (
    <a href={url} target="_blank" rel="noopener noreferrer">
      {children}
      <Icon name="external" size={13} />
    </a>
  ) : (
    <span>{children}</span>
  );
}
export function Drawer({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const previous = document.activeElement;
    const dialog = ref.current!;
    dialog.showModal();
    return () => {
      dialog.close();
      if (previous instanceof HTMLElement && previous.isConnected)
        previous.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className="drawer"
      aria-labelledby="drawer-title"
      onCancel={onClose}
    >
      <header className="drawer-heading">
        <span className="eyebrow">FIELD NOTES</span>
        <button
          className="icon-button"
          aria-label="Close details"
          onClick={onClose}
        >
          <Icon name="close" />
        </button>
      </header>
      <h2 id="drawer-title">{title}</h2>
      {children}
    </dialog>
  );
}
export function Sources({ sources }: { sources: Citation[] }) {
  return (
    <ul className="source-list">
      {sources.map((source, index) => {
        const { title, credit, history_url, modification, modified } =
          source.attribution ?? {};
        const provider =
          source.provider === "wikipedia" ? "Wikipedia" : "Wikidata";
        return (
          <li key={source.source_id + index}>
            <Link href={source.url}>
              {typeof title === "string" ? `${title} · ${provider}` : provider}
            </Link>
            <small>
              {typeof credit === "string" && `${credit} · `}
              <Link href={source.licence_url}>{source.licence}</Link>
              {" · "}Revision {source.revision}
              {safeUrl(history_url) && (
                <>
                  {" · "}
                  <Link href={history_url}>Contributor history</Link>
                </>
              )}
            </small>
            {modified === true && (
              <p className="attribution">
                {typeof modification === "string"
                  ? modification
                  : "Adapted from the source"}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}
export function PlaceNotes({ place }: { place: Place }) {
  return (
    <>
      <span className="badge">{place.category.replaceAll("_", " ")}</span>
      <p className="fine-print">
        Coordinates: {place.latitude.toFixed(5)}, {place.longitude.toFixed(5)}.
        The places list provides the same selections as the map.
      </p>
      {place.sections.map((section, index) => (
        <section key={index} className="source-section">
          <p>{section.text}</p>
          <Sources sources={section.citations} />
        </section>
      ))}
      {place.category === "destination" ? (
        <p>
          Destination discovery sources. Itinerary planning is currently
          available for London only.
        </p>
      ) : (
        <>
          <section className="visiting">
            <h3>Before you visit</h3>
            <dl>
              <div>
                <dt>Opening hours</dt>
                <dd>Unknown</dd>
              </div>
              <div>
                <dt>Admission price</dt>
                <dd>Unknown</dd>
              </div>
              <div>
                <dt>Ticket availability</dt>
                <dd>Unknown</dd>
              </div>
              <div>
                <dt>Accessible entry</dt>
                <dd>Unverified</dd>
              </div>
            </dl>
            <p>
              These cultural sources do not verify date-specific access, current
              prices or ticket inventory.
            </p>
          </section>
          {place.official_links.length > 0 && (
            <section>
              <h3>Source-listed official links</h3>
              {place.official_links.map((link) => (
                <p key={link.value}>
                  <Link href={link.value}>Visit official website</Link>
                </p>
              ))}
              <small>
                Provider-reported links; no booking or availability check.
              </small>
            </section>
          )}
        </>
      )}
    </>
  );
}
