// Section 2.1: the city beside the dashboard, and Evi on it. The drawing is fixed; what changes comes from
// /api/city as classes on the screen's root: which drawn cluster stands for a live cluster, the tone the core
// gave it (12.G5), and Evi's state read from the ledger. The city carries no number (2.1).

import "./city/thanhpho.css";
import "./city/dieukhien-thanhpho.css";
import "./city/tones.css";
import drawing from "./city/thanhpho.html?raw";

export { cityClasses } from "./cityClasses.ts";

export function City() {
  return <div className="thanhpho-goc" dangerouslySetInnerHTML={{ __html: drawing }} />;
}
