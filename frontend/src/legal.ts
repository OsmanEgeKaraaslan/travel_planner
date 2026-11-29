// Operator identity is build-time configuration. The placeholder marker is
// checked by scripts/release_checks.py --launch so a public build cannot ship it.
// Plain `||` lets the minifier drop the marker entirely once every value is set.
export const UNCONFIGURED = "OPERATOR-NOT-CONFIGURED";

export const operator = {
  name: import.meta.env.VITE_OPERATOR_NAME || UNCONFIGURED,
  contact: import.meta.env.VITE_OPERATOR_CONTACT || UNCONFIGURED,
  jurisdiction: import.meta.env.VITE_OPERATOR_JURISDICTION || UNCONFIGURED,
  effective: import.meta.env.VITE_LEGAL_EFFECTIVE_DATE || UNCONFIGURED,
} as const satisfies Record<string, string>;

export type LegalPageName = "privacy" | "terms" | "credits";

export interface Section {
  heading: string;
  paragraphs?: string[];
  items?: string[];
}

export const titles: Record<LegalPageName, string> = {
  privacy: "Privacy notice",
  terms: "Terms of use",
  credits: "Data sources and credits",
};

// Statements below describe implemented behaviour; update them with the code.
export function sections(page: LegalPageName): Section[] {
  if (page === "privacy") return privacy();
  if (page === "terms") return terms();
  return credits();
}

function privacy(): Section[] {
  return [
    {
      heading: "Who is responsible",
      paragraphs: [
        `${operator.name} operates this service and is the controller of the personal data described here. Contact: ${operator.contact}.`,
        "There are no user accounts. You are identified only by a random session cookie created when you first use the planner.",
      ],
    },
    {
      heading: "What we store",
      items: [
        "A session cookie (travel_session): random, HttpOnly, sent only to this site, expires after 30 days. It is strictly necessary to keep your saved trips; there are no advertising or analytics cookies.",
        "Browser storage (fieldtrip:ids:v1): the identifiers of your latest conversation, trip and review, kept only in your browser so the page can reopen them.",
        "Trip requests, planning constraints, saved itineraries and their revisions, linked to your session.",
        "Messages you send to the AI assistant and the tool results produced for them.",
        "For abuse and cost limits on AI requests: a truncated network prefix of your IP address (/24 for IPv4, /56 for IPv6), hashed with a key that changes weekly. Search rate limits use a hashed address held only in server memory.",
        "Operational logs record request timings, routes and error codes. They do not record IP addresses, cookies, message text or search queries. Proxy access logs are disabled.",
      ],
    },
    {
      heading: "How long we keep it",
      items: [
        "Conversation messages: deleted 30 days after they were written.",
        "AI run details and tool results: reduced to an expired placeholder after 7 days.",
        "Saved trips and their revisions: kept while your session is valid (at most 30 days after it was created), then erased within 24 hours.",
        'Using "Delete my data" revokes your session immediately; the remaining records are erased within 24 hours.',
        "Spending and quota accounting keeps amounts without content, for up to 90 days.",
        "Encrypted backups, on our server and at the backup storage provider, are kept for up to 30 days, so deleted data disappears from backups as they expire rather than immediately.",
      ],
    },
    {
      heading: "Who else receives data",
      paragraphs: [
        "Map tiles are loaded from the OpenStreetMap Foundation tile servers, which receive your IP address and the map area requested.",
        "Place photos are loaded from Wikimedia Commons (upload.wikimedia.org and thumb.wikimedia.org), which receive your IP address and the image requested.",
        "A separate backup storage provider holds copies of our database backups. They are encrypted on our server before upload, and the provider does not have the key.",
        "Only when live AI features are switched on (they are off unless the capabilities shown in the app say otherwise):",
      ],
      items: [
        "Cloudflare (Turnstile) checks that a live AI request comes from a person. It receives your IP address and browser signals.",
        "The configured language model provider, either Mistral AI or Google (Gemini API), receives your recent messages and planning context.",
        "The configured web search provider, either Brave Search or Tavily, receives short search queries generated for your request.",
        "Geoapify and HeiGIT (openrouteservice) receive coordinates for nearby places, opening details and routes.",
      ],
    },
    {
      heading: "Purpose and legal basis",
      paragraphs: [
        "We use this data to provide the planner you ask for (performance of a service you requested) and to protect the service from abuse and runaway cost (legitimate interests). We do not sell data, profile you for advertising or use your content to train models.",
      ],
    },
    {
      heading: "Your choices and rights",
      paragraphs: [
        'Use "Delete my data" at the bottom of the planner to revoke your session and erase what is linked to it. Clearing cookies also ends access, but the records then expire on the normal schedule instead of being erased early.',
        `Where data protection law such as the GDPR applies, you may ask for access, correction, erasure, restriction or objection, and you may complain to your data protection authority. Because there are no accounts, we can only act on data you can tie to your session. Contact ${operator.contact}.`,
        "This service is not directed at children under 16.",
      ],
    },
  ];
}

function terms(): Section[] {
  return [
    {
      heading: "The service",
      paragraphs: [
        `${operator.name} provides this cultural travel planner free of charge, as is, for personal, non-commercial planning. Features, limits and availability may change or stop at any time.`,
      ],
    },
    {
      heading: "Information, not bookings",
      items: [
        "The planner does not book, reserve, sell or pay for anything.",
        "Opening hours, prices, availability, routes and walking times may be missing, estimated or out of date. Each item shows its evidence status. Always confirm with the official source before you travel.",
        "Descriptions come from public sources such as Wikipedia and Wikidata and may contain errors.",
        "AI-generated explanations can be wrong. Treat them as suggestions backed by the listed sources, not as advice.",
      ],
    },
    {
      heading: "Acceptable use",
      items: [
        "Do not try to bypass rate limits, quotas, the human check or access controls.",
        "Do not use automated tools to collect data from the service in bulk or to place heavy load on it.",
        "Do not submit unlawful content, or personal data about other people.",
      ],
      paragraphs: [
        "We may block traffic or end sessions that break these rules or put the service at risk.",
      ],
    },
    {
      heading: "Liability",
      paragraphs: [
        "To the extent permitted by law, the service is provided without warranties, and the operator is not liable for losses arising from reliance on its information, including missed visits, closures, prices or travel disruption. Nothing in these terms limits liability that cannot be limited by law.",
        `These terms are governed by the law of ${operator.jurisdiction}.`,
      ],
    },
    {
      heading: "Content licences",
      paragraphs: [
        "Source text and data keep their original licences; see Data sources and credits.",
      ],
    },
  ];
}

function credits(): Section[] {
  return [
    {
      heading: "Place descriptions",
      items: [
        "Text excerpts from Wikipedia, licensed CC BY-SA 4.0. Each place's source drawer links the article, revision and attribution used.",
        "Structured facts from Wikidata, available under CC0 1.0.",
        'Which places are worth a visit is informed by the Wikivoyage London guide\'s listings, and "things to do nearby" ideas quote its descriptions with a link to the page (Wikivoyage contributors, CC BY-SA 4.0).',
      ],
    },
    {
      heading: "Maps",
      items: [
        "Map data © OpenStreetMap contributors, available under the Open Database License (ODbL). Tiles are provided by the OpenStreetMap Foundation.",
        "Maps are rendered with Leaflet (BSD-2-Clause).",
      ],
    },
    {
      heading: "Search",
      items: [
        "Semantic search uses the BAAI bge-small-en-v1.5 embedding model (MIT licence), run on this server.",
      ],
    },
    {
      heading: "Live providers",
      paragraphs: [
        "When enabled, results from Brave Search, Tavily, Geoapify and openrouteservice are labelled with their provider in the app and remain subject to those providers' terms.",
      ],
    },
  ];
}
