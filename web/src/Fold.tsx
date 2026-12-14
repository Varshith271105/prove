import { ChevronDown } from "lucide-react";
import { useState, type FieldsetHTMLAttributes, type ReactNode } from "react";

/** A form section with an arrow that folds it shut and open. Folded fields stay in the form and are sent as usual. */
export function Fold({ title, children, ...rest }: Omit<FieldsetHTMLAttributes<HTMLFieldSetElement>, "title"> & { title: ReactNode }) {
  const [open, setOpen] = useState(true);
  return (
    // a field the browser rejects must be on screen to be pointed at
    <fieldset {...rest} className={open ? "fold-box" : "fold-box folded"} onInvalidCapture={() => setOpen(true)}>
      <legend>
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
          <span>{title}</span>
          <i aria-hidden><ChevronDown size={18} /></i>
        </button>
      </legend>
      <div className="fold" inert={!open}><div>{children}</div></div>
    </fieldset>
  );
}
