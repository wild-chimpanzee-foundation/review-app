import { showToast, showErrorToast } from "../../shared/toast";
import { request } from "../../shared/http";
import type { Named } from "../../shared/dom";
import { t } from "../../shared/i18n";
import "./i18n";

type Account = {
  id: string;
  username: string;
  display_name: string;
  role: "admin" | "annotator";
  disabled: boolean;
  legacy_count: number;
  project_ids: string[];
};
type LegacyIdentity = { legacy_id: string; label: string };

function byId<T extends HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

function action(label: string, handler: () => void): HTMLButtonElement {
  const result = document.createElement("button");
  result.type = "button";
  result.textContent = t(label);
  result.onclick = handler;
  return result;
}

export function setupAccountAdmin(projects: () => Named[], currentAccount: () => string | undefined) {
  const dialog = byId<HTMLDialogElement>("admin-dialog");
  const openButton = byId<HTMLButtonElement>("manage-accounts");

  async function refresh() {
    const [accounts, legacy] = await Promise.all([
      request<Account[]>("/api/admin/accounts"),
      request<LegacyIdentity[]>("/api/admin/legacy-identities"),
    ]);
    const list = byId("account-list");
    list.replaceChildren();
    for (const account of accounts) {
      const row = document.createElement("article");
      row.className = "admin-account";
      const heading = document.createElement("div");
      heading.className = "admin-account-heading";
      const title = document.createElement("strong");
      title.textContent = `${account.display_name} · ${account.username}`;
      const role = document.createElement("span");
      role.className = "admin-account-badge";
      role.textContent = t(account.role === "admin" ? "Admin" : "Annotator");
      heading.append(title, role);
      if (account.disabled) {
        const disabled = document.createElement("span");
        disabled.className = "admin-account-badge disabled";
        disabled.textContent = t("disabled");
        heading.append(disabled);
      }
      row.append(heading);

      if (account.legacy_count) {
        const legacyLine = document.createElement("p");
        legacyLine.className = "admin-account-legacy";
        legacyLine.textContent = t("Mapped legacy identities: {count}", { count: account.legacy_count });
        row.append(legacyLine);
      }

      if (account.role === "admin") {
        const allProjects = document.createElement("span");
        allProjects.className = "admin-account-access-summary";
        allProjects.textContent = t("All projects");
        row.append(allProjects);
      } else {
        const access = document.createElement("details");
        access.className = "admin-account-access";
        const summary = document.createElement("summary");
        const selectedCount = account.project_ids.length;
        summary.textContent = t("Project access ({selected} of {total})", {
          selected: selectedCount,
          total: projects().length,
        });
        access.append(summary);
        const editor = document.createElement("div");
        editor.className = "admin-account-access-editor";
        const grants = document.createElement("div");
        grants.className = "admin-project-checks multi-select-list";
        const checkboxes: HTMLInputElement[] = [];
        for (const project of projects()) {
          const label = document.createElement("label");
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.value = project.id;
          checkbox.checked = account.project_ids.includes(project.id);
          checkbox.setAttribute("aria-label", project.name);
          checkboxes.push(checkbox);
          const name = document.createElement("span");
          name.textContent = project.name;
          label.append(checkbox, name);
          grants.append(label);
        }
        if (!projects().length) {
          const noProjects = document.createElement("span");
          noProjects.className = "hint";
          noProjects.textContent = t("No projects available");
          grants.append(noProjects);
        }
        const saveAccess = action("Save project access", () => {
          void request(`/api/admin/accounts/${encodeURIComponent(account.id)}/projects`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ project_ids: checkboxes.filter(input => input.checked).map(input => input.value) }),
          }).then(async () => {
            showToast("Project access saved for {username}.", { type: "success", values: { username: account.username } });
            await refresh();
          }).catch(showErrorToast);
        });
        saveAccess.classList.add("admin-account-save-access");
        editor.append(grants, saveAccess);
        access.append(editor);
        row.append(access);
      }

      if (account.id !== currentAccount()) {
        const actions = document.createElement("details");
        actions.className = "admin-account-actions";
        const summary = document.createElement("summary");
        summary.textContent = t("Account settings");
        actions.append(summary);
        const controls = document.createElement("div");
        controls.className = "admin-account-action-controls";
        if (account.role === "annotator") {
          const promote = action("Promote to admin", () => {
            if (!window.confirm(t("Promote {username} to admin?", { username: account.username }))) return;
            void request(`/api/admin/accounts/${encodeURIComponent(account.id)}/promote`, {
              method: "POST",
            }).then(async () => {
              showToast("Account promoted to admin: {username}.", { type: "success", values: { username: account.username } });
              await refresh();
            }).catch(showErrorToast);
          });
          controls.append(promote);
        }
        if (!account.disabled) {
          const password = document.createElement("input");
          password.type = "password";
          password.autocomplete = "new-password";
          password.minLength = 4;
          password.maxLength = 1024;
          password.placeholder = t("New password");
          password.setAttribute("aria-label", t("New password for {username}", { username: account.username }));
          const setPassword = action("Set password", () => {
            if (password.value.length < 4) {
              showToast("Password must be at least 4 characters.", { type: "warning" });
              return;
            }
            void request(`/api/admin/accounts/${encodeURIComponent(account.id)}/password`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ password: password.value }),
            }).then(() => {
              password.value = "";
              showToast("Password updated for {username}.", { type: "success", values: { username: account.username } });
            }).catch(showErrorToast);
          });
          const passwordRow = document.createElement("div");
          passwordRow.className = "admin-account-password";
          passwordRow.append(password, setPassword);
          controls.append(passwordRow);
        }
        const toggle = action(account.disabled ? "Enable" : "Disable", () => {
          const verb = account.disabled ? "enable" : "disable";
          void request(`/api/admin/accounts/${encodeURIComponent(account.id)}/${verb}`, {
            method: "POST",
          }).then(async () => {
            showToast(account.disabled ? "Account enabled: {username}." : "Account disabled: {username}.", { type: "success", values: { username: account.username } });
            await refresh();
          }).catch(showErrorToast);
        });
        if (!account.disabled) toggle.classList.add("danger");
        controls.append(toggle);
        actions.append(controls);
        row.append(actions);
      }
      list.append(row);
    }

    const legacySelect = byId<HTMLSelectElement>("legacy-id");
    legacySelect.replaceChildren(new Option(t("Choose a legacy ID"), ""), ...legacy.map(row =>
      new Option(row.label, row.legacy_id),
    ));
    const accountSelect = byId<HTMLSelectElement>("legacy-account");
    accountSelect.replaceChildren(new Option(t("Choose an account"), ""), ...accounts
      .filter(account => !account.disabled)
      .map(account => new Option(`${account.display_name} (${account.username})`, account.id)));
  }

  openButton.onclick = () => {
    void refresh().then(() => dialog.showModal()).catch(error => {
      dialog.showModal();
      showErrorToast(error);
    });
  };
  byId<HTMLButtonElement>("admin-close").onclick = () => dialog.close();
  document.addEventListener("review-language-change", () => {
    if (dialog.open) void refresh();
  });

  byId<HTMLFormElement>("legacy-map-form").onsubmit = async event => {
    event.preventDefault();
    try {
      const legacyId = byId<HTMLSelectElement>("legacy-id").value;
      const accountId = byId<HTMLSelectElement>("legacy-account").value;
      const result = await request<{ username: string }>("/api/admin/legacy-mappings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ legacy_id: legacyId, account_id: accountId }),
      });
      showToast("Legacy identity mapped to {username}.", { type: "success", values: { username: result.username } });
      await refresh();
    } catch (error) {
      showErrorToast(error);
    }
  };

  return (role: string) => {
    openButton.hidden = role !== "admin";
    if (role !== "admin" && dialog.open) dialog.close();
  };
}
