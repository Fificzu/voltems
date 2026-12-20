/** Human-readable data issues from the backend's language-neutral codes (coordinator.describe_issue). */
import { has, t, tOr } from "../i18n/i18n";

/** "field_status:battery_soc:unavailable" | "stale" | "not_numeric:grid_import_energy" */
export function describeIssue(code: string): string {
    const [kind = "", field, status] = code.split(":");
    const fieldLabel = field ? tOr(`field.${field}`, "issues.unknown_field") : "";
    if (kind === "field_status" && status) {
        return t("issues.field_status", {
            field: fieldLabel,
            status: tOr(`field_status.${status}`, "field_status.unknown"),
        });
    }
    if (has(`issues.${kind}`)) return t(`issues.${kind}`, { field: fieldLabel });
    return t("issues.unknown");
}
