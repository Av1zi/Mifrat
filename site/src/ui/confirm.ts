import { ROUTE_CHANGE } from "../state";
import { button } from "./button";
import { html } from "./html";

interface ConfirmText {
  title: string;
  body: string;
  confirm: string;
  cancel: string;
}

/** Asks before something that cannot be taken back. Resolves false on Cancel, Escape or a click outside. */
export function confirmDialog(text: ConfirmText): Promise<boolean> {
  const dialog = document.createElement("dialog");
  dialog.className = "confirm";
  dialog.setAttribute("aria-labelledby", "confirm-title");
  dialog.setAttribute("aria-describedby", "confirm-body");
  dialog.innerHTML = html`<form method="dialog" class="confirm__in">
    <h2 id="confirm-title">${text.title}</h2>
    <p id="confirm-body">${text.body}</p>
    <div class="confirm__actions">
      ${button({ label: text.cancel, data: { role: "confirm-no" } })}
      ${button({ label: text.confirm, className: "btn--danger", data: { role: "confirm-yes" } })}
    </div>
  </form>`.value;
  document.body.append(dialog);
  const opener = document.activeElement as HTMLElement | null;
  const leave = (): void => dialog.close();
  window.addEventListener(ROUTE_CHANGE, leave);
  return new Promise((resolve) => {
    dialog.addEventListener("click", (e) => {
      const target = e.target as HTMLElement;
      if (target.closest('[data-role="confirm-yes"]')) dialog.close("yes");
      // The dialog box itself is only hit through its backdrop: the form covers the rest.
      else if (target === dialog || target.closest('[data-role="confirm-no"]')) dialog.close();
    });
    dialog.addEventListener("close", () => {
      window.removeEventListener(ROUTE_CHANGE, leave);
      dialog.remove();
      if (opener?.isConnected) opener.focus();
      resolve(dialog.returnValue === "yes");
    });
    dialog.showModal();
  });
}
