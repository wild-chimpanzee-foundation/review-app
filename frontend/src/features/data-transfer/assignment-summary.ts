import type { AssignmentSummary } from "./api";
import { t } from "../../shared/i18n";

export function assignmentSummaryTable(rows: AssignmentSummary[], openAnnotator?: (name: string) => void) {
  const table = document.createElement("table");
  table.className = "transfer-summary-table";
  const headings = ["Annotator", "Cameras", "Videos", "Hours", "Reviewed", "Blank", "Non-blank", "Distance tasks", "Distance complete"];
  const header = table.createTHead().insertRow();
  for (const heading of headings) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.dataset.i18n = heading;
    cell.textContent = t(heading);
    header.append(cell);
  }
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    const reviewer = tr.insertCell();
    if (openAnnotator && row.video_count) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "flat";
      button.textContent = row.username;
      button.onclick = () => openAnnotator(row.annotator_id);
      reviewer.append(button);
    } else {
      reviewer.textContent = row.username;
    }
    const values = [row.cameras, row.video_count, row.hours.toFixed(2), row.labeled, row.blank, row.non_blank, row.distance_total, row.distance_completed];
    for (const value of values) tr.insertCell().textContent = String(value);
  }
  return table;
}
