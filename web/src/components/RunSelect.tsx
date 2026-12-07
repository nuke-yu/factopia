import { useEffect, useRef, useState } from "react";
import type { Run } from "../api";
import { t } from "../i18n";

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
  const second = selected?.idea_title || selected?.research_title_zh || "";
  return (
    <div ref={ref} className="relative">
      <button id={id} type="button" className="field w-auto min-w-[18rem] max-w-[46rem] text-left flex flex-col cursor-pointer"
        aria-haspopup="listbox" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="num text-sm truncate">{selected ? label(selected) : value || t("等待运行开始…")}</span>
        {second && <span className="text-xs text-faint truncate">{second}</span>}
      </button>
      {open && (
        <div className="absolute right-0 z-50 mt-1 w-[min(90vw,46rem)] max-h-80 overflow-y-auto rounded border border-line bg-bg shadow-lg p-1"
          role="listbox" aria-label={t("运行")}>
          {!value && <div className="px-2 py-1.5 text-sm text-muted">{t("等待运行开始…")}</div>}
          {runs.map((r) => {
            const sub = r.idea_title || r.research_title_zh || "";
            return (
              <button key={r.run_id} type="button" role="option" aria-selected={r.run_id === value}
                className={`w-full flex flex-col gap-0 rounded px-2 py-1.5 text-left cursor-pointer hover:bg-accent/10 ${
                  r.run_id === value ? "bg-accent/10" : ""}`}
                onClick={() => { onChange(r.run_id); setOpen(false); }}>
                <span className="num text-sm truncate">{label(r)}</span>
                {sub && <span className="text-xs text-faint truncate">{sub}</span>}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
