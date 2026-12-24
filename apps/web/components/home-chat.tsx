"use client";
import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { Paperclip } from "lucide-react";
import { AskBar } from "@/components/ask-bar";
import { Notice } from "@/components/kit";
import { api, DEFAULT_OBJECTIVE, SUPPORTED_FORMATS, type Answer } from "@/lib/api";
import { useDatasets } from "@/lib/queries";

const note = (answer: string): Answer => ({ status: "not_measured", answer, evidence: [] });
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Attach a file and ask. The first question about a file runs its analysis, then answers from the measurements. */
export function HomeChat() {
  const queryClient = useQueryClient();
  const datasets = useDatasets();
  const picker = useRef<HTMLInputElement>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [upload, setUpload] = useState<{ busy?: boolean; error?: string }>({});
  const files = (datasets.data ?? []).filter((d) => d.status === "validated");
  const file = files.find((d) => d.id === chosen) ?? files[0];

  async function attach(f: File) {
    setUpload({ busy: true });
    try {
      const d = await api.uploadDataset({ file: f });
      await queryClient.invalidateQueries({ queryKey: ["datasets"] });
      setChosen(d.id);
      setUpload(d.status === "validated" ? {} : { error: `${d.filename} could not be read as a signal. See Data Explorer for the reason.` });
    } catch (e) {
      setUpload({ error: e instanceof Error ? e.message : "The file could not be uploaded." });
    }
  }

  async function send(question: string): Promise<Answer> {
    if (!file) {
      picker.current?.click();
      return note("Attach a signal file first, using the paperclip, then ask again.");
    }
    let run = (await api.analyses()).find((a) => a.dataset_id === file.id && a.status === "completed");
    if (!run) {
      run = await api.createAnalysis({ dataset_id: file.id, objective: DEFAULT_OBJECTIVE, mode: "auto", options: {} });
      for (let i = 0; i < 90 && (run.status === "queued" || run.status === "running"); i++) {
        await wait(1000);
        const id: string = run.id;
        run = (await api.analyses()).find((a) => a.id === id) ?? run;
      }
      queryClient.invalidateQueries();
      if (run.status === "escalated") return note("This result needs your review first. Open the Analysis page to accept or reject it.");
      if (run.status !== "completed") return note("The analysis did not finish. Check the Analysis page.");
    }
    try {
      return await api.ask(run.id, question);
    } catch (e) {
      return note(e instanceof Error ? e.message : "That question could not be answered.");
    }
  }

  return (
    <section className="appear flex flex-col gap-3 py-6" aria-label="Ask about your signal">
      <h2 className="text-center text-2xl font-semibold tracking-tight">What do you want to know about your signal?</h2>
      <p className="text-center text-sm text-muted-foreground">
        {upload.busy ? "Uploading…" : file ? <>Asking about <strong className="text-foreground">{file.filename}</strong>. <Link href="/analysis" className="text-primary hover:underline">See graphs</Link></> : "Attach a CSV, TXT, WAV or NPY file with the paperclip, then ask."}
      </p>
      {upload.error && <Notice tone="error">{upload.error}</Notice>}
      <input ref={picker} type="file" className="hidden" accept={SUPPORTED_FORMATS.map((f) => `.${f}`).join(",")}
        onChange={(e) => { const f = e.target.files?.[0]; if (f) attach(f); e.target.value = ""; }} />
      <AskBar key={file?.id ?? "none"} inline send={send} leading={
        <button type="button" aria-label="Attach a signal file" title="Attach a signal file" disabled={upload.busy} onClick={() => picker.current?.click()}
          className="grid size-9 shrink-0 place-items-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground disabled:opacity-40"><Paperclip className="size-4" /></button>} />
    </section>
  );
}
