"use client";
import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ArrowUp } from "lucide-react";
import { cn } from "@/lib/utils";
import type { Answer } from "@/lib/api";

const NOTE: Partial<Record<Answer["status"], string>> = { not_measured: "Not measured", withheld: "Answer withheld", unavailable: "Model unavailable" };
const EXAMPLES = ["When do sudden spikes happen?", "What is the main frequency?", "Does the level change?"];

/** Answer text: a lead sentence, then "- Label: text" lines shown as a list. */
function AnswerText({ text }: { text: string }) {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  const points = lines.filter((l) => l.startsWith("- ")).map((l) => l.slice(2));
  return (
    <div className="flex flex-col gap-2 leading-relaxed">
      {lines.filter((l) => !l.startsWith("- ")).map((l) => <p key={l}>{l}</p>)}
      {points.length > 0 && (
        <ul className="flex flex-col gap-1.5">
          {points.map((p) => {
            const colon = p.indexOf(": ");
            const labelled = colon > 0 && colon < 40;
            return (
              <li key={p} className="border-l-2 border-primary pl-2.5">
                {labelled && <span className="font-semibold">{p.slice(0, colon)}: </span>}
                {labelled ? p.slice(colon + 2) : p}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

/** Chat-style question box. Pinned to the bottom of the page unless `inline`. */
export function AskBar({ send: run, inline, leading, placeholder = "Ask anything about your file" }: {
  send: (question: string) => Promise<Answer>; inline?: boolean; leading?: React.ReactNode; placeholder?: string;
}) {
  const [question, setQuestion] = useState("");
  const [thread, setThread] = useState<{ q: string; a: Answer }[]>([]);
  const end = useRef<HTMLDivElement>(null);
  const ask = useMutation({
    mutationFn: run,
    onSuccess: (a, q) => { setThread((t) => [...t, { q, a }]); setQuestion(""); },
  });
  const send = (q: string) => { if (q.trim().length >= 3 && !ask.isPending) ask.mutate(q.trim()); };
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [thread.length, ask.isPending]);
  const open = thread.length > 0 || ask.isPending || ask.isError;

  return (
    <div className={cn("group mx-auto flex w-full max-w-3xl flex-col gap-2", !inline && "sticky bottom-3 z-20")}>
      {open && (
        <div className="max-h-[55vh] overflow-y-auto rounded-xl border border-border bg-card p-3 shadow-lg" aria-live="polite">
          <button type="button" onClick={() => { setThread([]); ask.reset(); }} className="float-left text-xs text-muted-foreground hover:text-foreground">Clear chat</button>
          {thread.map((t, i) => (
            <div key={i} className="appear mb-3 flex flex-col gap-2 text-sm">
              <p className="max-w-[80%] self-end rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-primary-foreground">{t.q}</p>
              <div className="max-w-[90%] self-start rounded-2xl rounded-bl-sm bg-muted px-3.5 py-2">
                {NOTE[t.a.status] && <p className="text-xs font-semibold text-muted-foreground">{NOTE[t.a.status]}</p>}
                <AnswerText text={t.a.answer} />
                {!!t.a.evidence?.length && (
                  <details className="mt-2 text-xs text-muted-foreground">
                    <summary className="cursor-pointer hover:text-foreground">Measurements used ({t.a.evidence.length})</summary>
                    <ul className="mt-1 list-disc pl-4">{t.a.evidence.map((e) => <li key={e}>{e}</li>)}</ul>
                  </details>
                )}
              </div>
            </div>
          ))}
          {ask.isPending && (
            <div className="flex flex-col gap-2 text-sm">
              <p className="max-w-[80%] self-end rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-primary-foreground">{ask.variables}</p>
              <p className="animate-pulse self-start rounded-2xl rounded-bl-sm bg-muted px-3.5 py-2 text-muted-foreground">Working on it…</p>
            </div>
          )}
          {ask.isError && <p className="text-sm text-destructive">{ask.error.message}</p>}
          <div ref={end} />
        </div>
      )}
      {!open && (
        <div className={cn("flex-wrap justify-center gap-2 group-focus-within:flex", inline ? "order-last flex" : "hidden")}>
          {EXAMPLES.map((q) => <button key={q} type="button" onClick={() => send(q)} className="rounded-full border border-border bg-card px-3 py-1 text-xs shadow-sm transition hover:-translate-y-0.5 hover:border-primary">{q}</button>)}
        </div>
      )}
      <form className="flex items-center gap-2 rounded-full border border-input bg-card py-1.5 pl-3 pr-1.5 shadow-lg transition focus-within:border-primary" onSubmit={(e) => { e.preventDefault(); send(question); }}>
        {leading ?? <span className="w-2" />}
        <label htmlFor="ask" className="sr-only">Ask about your file</label>
        <input id="ask" value={question} maxLength={500} autoComplete="off" onChange={(e) => setQuestion(e.target.value)} placeholder={placeholder}
          className="min-w-0 flex-1 bg-transparent py-1.5 text-sm outline-none" />
        <button type="submit" aria-label="Send question" disabled={question.trim().length < 3 || ask.isPending}
          className="grid size-9 shrink-0 place-items-center rounded-full bg-primary text-primary-foreground transition active:scale-90 disabled:opacity-40"><ArrowUp className="size-4" /></button>
      </form>
    </div>
  );
}
