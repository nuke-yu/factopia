import { useEffect, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";

type Tip = { left: number; width: number; maxHeight: number; top?: number; bottom?: number };

/**
 * 悬停浮层：显示完整文本（如投资假设），限高、可滚动。
 * - 显示防抖 140ms（快速划过不弹）；隐藏延迟 80ms；
 * - 鼠标可移入浮层继续滚动；页面滚动 / 缩放时关闭（浮层内部滚动不关闭）。
 */
export default function HoverTooltip({ text, children, className = "", placement = "bottom" }: {
  text?: string | null;
  children: ReactNode;
  className?: string;
  placement?: "bottom" | "left";
}) {
  const content = (text || "").trim();
  const [tip, setTip] = useState<Tip | null>(null);
  const showTimer = useRef<number | null>(null);
  const hideTimer = useRef<number | null>(null);
  const tipRef = useRef<HTMLDivElement>(null);

  const clearShow = () => {
    if (showTimer.current !== null) {
      window.clearTimeout(showTimer.current);
      showTimer.current = null;
    }
  };
  const clearHide = () => {
    if (hideTimer.current !== null) {
      window.clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
  };
  const scheduleHide = () => {
    clearHide();
    hideTimer.current = window.setTimeout(() => setTip(null), 80);
  };
  const leave = () => { clearShow(); scheduleHide(); };

  useEffect(() => () => { clearShow(); clearHide(); }, []);
  useEffect(() => {
    if (!tip) return;
    const onWindowChange = (e: Event) => {
      if (e.target instanceof Node && tipRef.current?.contains(e.target)) return;   // 浮层内部滚动不关闭
      setTip(null);
    };
    window.addEventListener("scroll", onWindowChange, true);
    window.addEventListener("resize", onWindowChange);
    return () => {
      window.removeEventListener("scroll", onWindowChange, true);
      window.removeEventListener("resize", onWindowChange);
    };
  }, [tip]);

  const scheduleShow = (e: ReactMouseEvent<HTMLDivElement>) => {
    if (!content) return;
    clearShow();
    clearHide();
    const rect = e.currentTarget.getBoundingClientRect();
    const maxHeight = Math.min(256, Math.round(window.innerHeight * 0.5));
    let next: Tip;
    if (placement === "left") {
      // 放在锚点左侧，避免盖住下拉选项；左侧空间不足时放右侧
      const width = Math.min(520, window.innerWidth - 16);
      let left = rect.left - width - 8;
      if (left < 8) left = Math.min(rect.right + 8, window.innerWidth - width - 8);
      const top = Math.max(8, Math.min(rect.top, window.innerHeight - maxHeight - 8));
      next = { left, width, maxHeight, top };
    } else {
      const width = Math.min(640, window.innerWidth - 16);
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
      const below = rect.bottom + 8 + maxHeight <= window.innerHeight;
      next = { left, width, maxHeight, ...(below ? { top: rect.bottom + 8 } : { bottom: window.innerHeight - rect.top + 8 }) };
    }
    showTimer.current = window.setTimeout(() => setTip(next), 140);   // 防抖：快速划过不弹
  };

  return (
    <div className={className} onMouseEnter={scheduleShow} onMouseLeave={leave}>
      {children}
      {tip && (
        <div ref={tipRef} role="tooltip"
          style={{ position: "fixed", left: tip.left, width: tip.width, maxHeight: tip.maxHeight,
                   ...(tip.top !== undefined ? { top: tip.top } : { bottom: tip.bottom }) }}
          className="z-[60] overflow-y-auto overscroll-contain rounded border border-line bg-bg p-3 text-xs leading-relaxed text-muted shadow-lg"
          onMouseEnter={clearHide} onMouseLeave={leave}>
          <div className="whitespace-pre-wrap">{content}</div>
        </div>
      )}
    </div>
  );
}
