"use client";
import { useRef, useState } from "react";
import Link from "next/link";
import { Upload } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Notice, PageHeader, Panel } from "@/components/kit";
import { useUploadDataset } from "@/lib/queries";
import { MAX_UPLOAD_MB, SUPPORTED_FORMATS } from "@/lib/api";
import { cn } from "@/lib/utils";

function validate(file: File): string | null {
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  if (!SUPPORTED_FORMATS.includes(ext as (typeof SUPPORTED_FORMATS)[number])) return `".${ext}" is not supported. Use ${SUPPORTED_FORMATS.map((f) => "." + f).join(", ")}.`;
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) return `The file is larger than ${MAX_UPLOAD_MB} MB.`;
  return null;
}

function Dropzone() {
  const upload = useUploadDataset();
  const inputRef = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rate, setRate] = useState("");
  const added = upload.data;

  const send = (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    const parsed = rate.trim() === "" ? undefined : Number(rate);
    const problem = validate(file) ?? (parsed !== undefined && !(parsed > 0) ? "Sampling rate must be a positive number." : null);
    setError(problem);
    if (!problem) upload.mutate({ file, sampleRate: parsed }, { onError: (e) => setError(e.message) });
  };

  return (
    <Panel title="Add a signal">
      <div
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); send(e.dataTransfer.files); }}
        className={cn("flex flex-col items-start gap-3 rounded-sm border border-dashed border-input p-4", over && "border-primary bg-primary/5")}
      >
        <p className="text-sm text-muted-foreground">Drop a file here, or choose one. Files up to {MAX_UPLOAD_MB} MB.</p>
        <Button variant="outline" disabled={upload.isPending} onClick={() => inputRef.current?.click()}>
          <Upload /> {upload.isPending ? "Uploading…" : "Choose file"}
        </Button>
        <input ref={inputRef} type="file" hidden accept={SUPPORTED_FORMATS.map((f) => "." + f).join(",")} onChange={(e) => { send(e.target.files); e.target.value = ""; }} />
        <p className="text-xs text-muted-foreground">Supported: {SUPPORTED_FORMATS.map((f) => "." + f).join("  ")}</p>
      </div>
      <div className="mt-3 flex flex-col gap-1">
        <label htmlFor="rate" className="text-sm font-medium">Sampling rate in Hz <span className="font-normal text-muted-foreground">(optional)</span></label>
        <input id="rate" inputMode="decimal" value={rate} onChange={(e) => setRate(e.target.value)} placeholder="e.g. 1000"
          className="w-40 rounded-sm border border-input bg-background px-2.5 py-1.5 text-sm outline-none focus-visible:border-ring" />
        <p className="text-xs text-muted-foreground">Only needed when the file has no time column or header. WAV files and files with a time column carry their own.</p>
      </div>
      {error && <div className="mt-3"><Notice tone="error">{error}</Notice></div>}
      {!error && added && !upload.isPending && (
        added.status === "validated" ? (
          <div className="mt-3 flex flex-col items-start gap-2">
            <Notice>{added.filename} was added and passed the quality checks.</Notice>
            <Button nativeButton={false} render={<Link href="/workbench" />}>Analyze it</Button>
          </div>
        ) : (
          <div className="mt-3">
            <Notice tone="error">{added.filename} cannot be analyzed. {added.quality?.filter((q) => q.severity === "error").map((q) => q.message).join(" ")}</Notice>
          </div>
        )
      )}
    </Panel>
  );
}

export default function DataExplorerPage() {
  return (
    <>
      <PageHeader title="Data Explorer" description="Upload a signal file to analyze." />
      <div className="max-w-xl"><Dropzone /></div>
    </>
  );
}
