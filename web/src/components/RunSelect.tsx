import { useEffect, useRef, useState } from "react";
import type { Run } from "../api";
import { t } from "../i18n";
import HoverTooltip from "./HoverTooltip";

/**
 * 运行选择下拉：第一行由各页面传入的 label 决定，第二行显示来源线索 /
 * 研究标题（小字号），便于识别。原生 select 无法做两行，故用自定义下拉。
 */
export default function RunSelect({ runs, value, onChange, label, id }: {
  runs: Run[];
  value: string;
  onChange: (v: string) => void;
  label: (r: Run) => string;
  id: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  const selected = runs.find((r) => r.run_id === value);
  const second = selected?.hypothesis_zh || selected?.idea_title || selected?.research_title_zh || "";
  return (
    <div ref={ref} className="relative w-full min-w-0 max-w-[30rem]">
      <HoverTooltip text={open ? "" : (selected?.hypothesis_zh || "")} className="block">
        <div id={id} role="button" tabIndex={0} aria-haspopup="listbox" aria-expanded={open}
          className="field w-full min-w-0 text-left flex flex-col cursor-pointer select-none"
          onClick={() => setOpen((o) => !o)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen((o) => !o); }
          }}>
          <span className="num text-sm truncate">{selected ? label(selected) : value || t("等待运行开始…")}</span>
          {second && <span className="text-xs text-faint truncate">{second}</span>}
        </div>
      </HoverTooltip>
      {open && (
        <ul className="absolute right-0 z-50 mt-1 m-0 w-[min(90vw,40rem)] max-h-80 overflow-y-auto list-none rounded border border-line bg-bg shadow-lg p-1"
          role="listbox" aria-label={t("运行")}>
          {!value && <li className="px-2 py-1.5 text-sm text-muted">{t("等待运行开始…")}</li>}
          {runs.map((r) => {
            const sub = r.hypothesis_zh || r.idea_title || r.research_title_zh || "";
            return (
              <li key={r.run_id}>
                <HoverTooltip text={r.hypothesis_zh || ""} className="block" placement="left">
                  <button type="button" role="option" aria-selected={r.run_id === value}
                    className={`w-full flex flex-col gap-0 rounded px-2 py-1.5 text-left cursor-pointer hover:bg-accent/10 ${
                      r.run_id === value ? "bg-accent/10" : ""}`}
                    onClick={() => { onChange(r.run_id); setOpen(false); }}>
                    <span className="num text-sm truncate">{label(r)}</span>
                    {sub && <span className="text-xs text-faint truncate">{sub}</span>}
                  </button>
                </HoverTooltip>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
