import { createRoot } from "react-dom/client";
import { LegalPage } from "./LegalPage";
import type { LegalPageName } from "./legal";
import "./styles.css";

// Static pages: no API, cookie or third-party request, so they load during outages.
const page = document.body.dataset.page as LegalPageName;
createRoot(document.getElementById("root")!).render(<LegalPage page={page} />);
