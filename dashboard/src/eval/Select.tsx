import { type KeyboardEvent, type ReactNode, useEffect, useId, useRef, useState } from "react";
import { CheckIcon, ChevronDownIcon } from "../components/icons";

export interface SelectOption<T extends string> {
  value: T;
  label: string;
  /** Second line under the label (counts, what the option does). */
  detail?: ReactNode;
  /** Small tag on the right, e.g. "full run" or "no qa.txt". */
  tag?: { text: string; tone: "brand" | "amber" | "slate" };
}

interface Props<T extends string> {
  id: string;
  value: T;
  options: SelectOption<T>[];
  onChange: (value: T) => void;
  disabled?: boolean;
  /** Labelled by the field's <label htmlFor={id}>. */
  "aria-describedby"?: string;
}

const TAG_TONE = {
  brand: "bg-brand-50 text-brand-700 ring-brand-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  slate: "bg-slate-50 text-slate-600 ring-slate-200",
} as const;

/**
 * A listbox dropdown in the chat UI's style (rounded-lg, slate border, brand focus),
 * instead of the browser's own <select>. Keyboard: ↑ ↓ Home End to move, Enter / Space to
 * pick, Escape to close, letters to jump.
 */
export function Select<T extends string>(props: Props<T>) {
  const { id, value, options, onChange, disabled } = props;
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const listId = useId();
  const selected = options.find((o) => o.value === value) ?? options[0];

  // Click outside closes.
  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  // Opening puts focus on the list, on the chosen option.
  useEffect(() => {
    if (open) list.current?.focus();
  }, [open]);

  // Keep the active option in view.
  useEffect(() => {
    if (!open) return;
    list.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  // Disabled while open (a run started): close.
  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);

  const openList = () => {
    if (disabled) return;
    setActive(Math.max(0, options.findIndex((o) => o.value === value)));
    setOpen(true);
  };

  const choose = (index: number) => {
    const option = options[index];
    if (!option) return;
    onChange(option.value);
    setOpen(false);
    button.current?.focus();
  };

  const onButtonKey = (event: KeyboardEvent) => {
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) {
      event.preventDefault();
      openList();
    }
  };

  const onListKey = (event: KeyboardEvent) => {
    const last = options.length - 1;
    const keys: Record<string, () => void> = {
      ArrowDown: () => setActive((i) => Math.min(last, i + 1)),
      ArrowUp: () => setActive((i) => Math.max(0, i - 1)),
      Home: () => setActive(0),
      End: () => setActive(last),
      Enter: () => choose(active),
      " ": () => choose(active),
      Escape: () => {
        setOpen(false);
        button.current?.focus();
      },
      Tab: () => setOpen(false),
    };
    const action = keys[event.key];
    if (action) {
      if (event.key !== "Tab") event.preventDefault();
      action();
      return;
    }
    // Type-ahead: jump to the next option starting with that letter.
    if (event.key.length === 1) {
      const letter = event.key.toLowerCase();
      const order = [...options.keys()].map((k) => (active + 1 + k) % options.length);
      const hit = order.find((i) => options[i].label.toLowerCase().startsWith(letter));
      if (hit !== undefined) setActive(hit);
    }
  };

  return (
    <div ref={root} className="relative">
      <button
        ref={button}
        id={id}
        type="button"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-describedby={props["aria-describedby"]}
        onClick={() => (open ? setOpen(false) : openList())}
        onKeyDown={onButtonKey}
        className={`group flex w-full items-center gap-2 rounded-lg border bg-white px-3 py-2 text-left text-sm shadow-sm transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-400 disabled:shadow-none ${
          open
            ? "border-brand-500 ring-2 ring-brand-200"
            : "border-slate-300 hover:border-brand-500 hover:bg-brand-50/40 disabled:hover:border-slate-300 disabled:hover:bg-slate-50"
        }`}
      >
        <span className="min-w-0 flex-1 truncate text-slate-800 group-disabled:text-slate-400">
          {selected?.label}
        </span>
        {selected?.tag && <Tag tag={selected.tag} />}
        <ChevronDownIcon
          className={`size-4 shrink-0 text-slate-400 transition-transform duration-200 group-hover:text-brand-600 group-disabled:text-slate-300 ${
            open ? "rotate-180 text-brand-600" : ""
          }`}
        />
      </button>

      {open && (
        <ul
          ref={list}
          id={listId}
          role="listbox"
          tabIndex={-1}
          aria-labelledby={id}
          aria-activedescendant={`${listId}-${active}`}
          onKeyDown={onListKey}
          className="kc-menu-in absolute top-full right-0 left-0 z-30 mt-1.5 max-h-72 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1 shadow-lg focus:outline-none"
        >
          {options.map((option, index) => {
            const isSelected = option.value === value;
            const isActive = index === active;
            return (
              <li
                key={option.value}
                id={`${listId}-${index}`}
                data-index={index}
                role="option"
                aria-selected={isSelected}
                onMouseEnter={() => setActive(index)}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(index)}
                className={`flex cursor-pointer items-start gap-2.5 rounded-lg px-3 py-2 text-sm transition-colors ${
                  isActive ? "bg-brand-50" : ""
                }`}
              >
                <span className="min-w-0 flex-1">
                  <span
                    className={`flex items-center gap-2 ${
                      isSelected ? "font-medium text-brand-700" : isActive ? "text-slate-900" : "text-slate-700"
                    }`}
                  >
                    <span className="truncate">{option.label}</span>
                    {option.tag && <Tag tag={option.tag} />}
                  </span>
                  {option.detail && <span className="mt-0.5 block text-xs text-slate-500">{option.detail}</span>}
                </span>
                <CheckIcon
                  className={`mt-0.5 size-4 shrink-0 text-brand-600 ${isSelected ? "kc-pop" : "invisible"}`}
                />
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function Tag({ tag }: { tag: NonNullable<SelectOption<string>["tag"]> }) {
  return (
    <span
      className={`shrink-0 rounded-full px-1.5 py-px text-[10px] font-semibold tracking-wide uppercase ring-1 ${TAG_TONE[tag.tone]}`}
    >
      {tag.text}
    </span>
  );
}
