import "./shared/toast.css";
import "./shared/style.css";
import "./features/distance-review/page.css";
import "./shared/lucide.css";
import "./app/header";
import { startWorkspace } from "./app/workspace";
import { initializeI18n } from "./shared/i18n";
import { hydrateIcons } from "./shared/lucide";

initializeI18n();
hydrateIcons();
startWorkspace();
