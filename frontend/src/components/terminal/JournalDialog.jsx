import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { api, errMsg, mediaUrl } from "@/lib/api";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { UploadSimple, Trash, ImageSquare, X, Paperclip } from "@phosphor-icons/react";
import { fmtUsd } from "@/lib/format";

const box = "mono text-xs bg-black/40 border-white/15 h-9 mt-1";

export default function JournalDialog({ open, onOpenChange, symbol }) {
  const [entries, setEntries] = useState([]);
  const [stats, setStats] = useState(null);
  const [form, setForm] = useState({ symbol: symbol || "BTCUSD", direction: "long", notes: "", tags: "", pnl: "", r_multiple: "" });
  const [attached, setAttached] = useState([]); // {id, name}
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef(null);

  const load = async () => {
    try {
      const { data } = await api.journalList();
      setEntries(data.entries);
      setStats(data.stats);
    } catch {}
  };
  useEffect(() => { if (open) { load(); setForm((f) => ({ ...f, symbol: symbol || f.symbol })); } }, [open]); // eslint-disable-line

  const onFiles = async (e) => {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    setUploading(true);
    for (const f of files) {
      const fd = new FormData();
      fd.append("file", f);
      try {
        const { data } = await api.uploadMedia(fd);
        setAttached((a) => [...a, { id: data.file.id, name: data.file.original_filename, ct: data.file.content_type }]);
        toast.success(`Uploaded ${data.file.original_filename}`);
      } catch (err) {
        toast.error(errMsg(err.response?.data?.detail, err.message));
      }
    }
    setUploading(false);
    if (fileRef.current) fileRef.current.value = "";
  };

  const save = async () => {
    setBusy(true);
    try {
      await api.journalCreate({
        symbol: form.symbol, direction: form.direction, notes: form.notes,
        tags: form.tags.split(",").map((t) => t.trim()).filter(Boolean),
        pnl: form.pnl ? Number(form.pnl) : undefined,
        r_multiple: form.r_multiple ? Number(form.r_multiple) : undefined,
        screenshot_ids: attached.map((a) => a.id),
      });
      toast.success("Journal entry saved");
      setForm({ symbol: form.symbol, direction: "long", notes: "", tags: "", pnl: "", r_multiple: "" });
      setAttached([]);
      load();
    } catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
    finally { setBusy(false); }
  };

  const del = async (id) => {
    try { await api.journalDelete(id); toast.success("Deleted"); load(); }
    catch (e) { toast.error(errMsg(e.response?.data?.detail, e.message)); }
  };

  const isImg = (ct) => (ct || "").startsWith("image/");

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="bg-panel border-white/15 text-white max-w-3xl" data-testid="journal-dialog">
        <DialogHeader>
          <DialogTitle className="tracking-tight">Trade Journal</DialogTitle>
          <DialogDescription className="mono text-xs text-txtsec">
            Log trades with notes, tags &amp; screenshots. Files stored in encrypted object storage.
          </DialogDescription>
        </DialogHeader>

        {stats && (
          <div className="grid grid-cols-4 gap-2 mono text-xs">
            {[["Entries", stats.count], ["Win Rate", `${stats.win_rate}%`], ["Avg R", `${stats.avg_r}R`], ["Net P&L", fmtUsd(stats.net_pnl)]].map(([l, v]) => (
              <div key={l} className="border border-white/10 rounded-sm px-3 py-2">
                <div className="overline">{l}</div>
                <div className={`text-sm ${l === "Net P&L" ? (stats.net_pnl >= 0 ? "text-buy" : "text-sell") : "text-white"}`}>{v}</div>
              </div>
            ))}
          </div>
        )}

        <div className="grid grid-cols-2 gap-4">
          {/* form */}
          <div className="space-y-2 border-r border-white/10 pr-4">
            <div className="overline">New Entry</div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="overline">Symbol</label>
                <Input className={box} value={form.symbol} onChange={(e) => setForm({ ...form, symbol: e.target.value.toUpperCase() })} data-testid="jr-symbol" />
              </div>
              <div>
                <label className="overline">Direction</label>
                <div className="grid grid-cols-2 gap-1 mt-1">
                  {["long", "short"].map((d) => (
                    <button key={d} onClick={() => setForm({ ...form, direction: d })} data-testid={`jr-dir-${d}`}
                      className={`mono text-[11px] h-9 rounded-sm ${form.direction === d ? (d === "long" ? "bg-buy text-black" : "bg-sell text-white") : "bg-white/5 text-txtsec"}`}>
                      {d.toUpperCase()}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <label className="overline">P&amp;L ($)</label>
                <Input className={box} value={form.pnl} onChange={(e) => setForm({ ...form, pnl: e.target.value })} data-testid="jr-pnl" />
              </div>
              <div>
                <label className="overline">R Multiple</label>
                <Input className={box} value={form.r_multiple} onChange={(e) => setForm({ ...form, r_multiple: e.target.value })} data-testid="jr-r" />
              </div>
            </div>
            <div>
              <label className="overline">Tags (comma separated)</label>
              <Input className={box} value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} placeholder="breakout, fomc, scalp" data-testid="jr-tags" />
            </div>
            <div>
              <label className="overline">Notes</label>
              <textarea className="w-full mono text-xs bg-black/40 border border-white/15 rounded-sm mt-1 p-2 h-20 resize-none"
                value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} data-testid="jr-notes" />
            </div>

            <input ref={fileRef} type="file" multiple accept="image/*,.pdf,.csv,.txt" className="hidden" onChange={onFiles} data-testid="jr-file-input" />
            <Button onClick={() => fileRef.current?.click()} disabled={uploading}
              className="w-full bg-white/10 hover:bg-white/15 h-9 rounded-sm mono text-xs" data-testid="jr-upload-btn">
              <UploadSimple size={14} className="mr-1" /> {uploading ? "Uploading…" : "Attach Screenshot / File"}
            </Button>

            {attached.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {attached.map((a) => (
                  <div key={a.id} className="relative w-14 h-14 border border-white/15 rounded-sm overflow-hidden group">
                    {isImg(a.ct)
                      ? <img src={mediaUrl(a.id)} alt={a.name} className="w-full h-full object-cover" />
                      : <div className="w-full h-full grid place-items-center"><Paperclip size={16} className="text-txtsec" /></div>}
                    <button onClick={() => setAttached((x) => x.filter((y) => y.id !== a.id))}
                      className="absolute top-0 right-0 bg-black/70 p-0.5 opacity-0 group-hover:opacity-100"><X size={10} /></button>
                  </div>
                ))}
              </div>
            )}

            <Button onClick={save} disabled={busy} className="w-full bg-volt hover:bg-volt/90 h-9 rounded-sm mono text-xs" data-testid="jr-save-btn">
              Save Entry
            </Button>
          </div>

          {/* list */}
          <div className="space-y-2 max-h-[52vh] overflow-auto">
            <div className="overline">History</div>
            {entries.length === 0 && <div className="mono text-xs text-txtmuted py-6 text-center">— no entries yet —</div>}
            {entries.map((e) => (
              <div key={e.id} className="border border-white/10 rounded-sm p-2" data-testid={`jr-entry-${e.id}`}>
                <div className="flex items-center justify-between">
                  <span className="mono text-xs font-semibold">
                    {e.symbol} <span className={e.direction === "long" ? "text-buy" : "text-sell"}>{e.direction?.toUpperCase()}</span>
                  </span>
                  <div className="flex items-center gap-2">
                    {e.pnl != null && <span className={`mono text-[11px] ${e.pnl >= 0 ? "text-buy" : "text-sell"}`}>{fmtUsd(e.pnl)}</span>}
                    <button onClick={() => del(e.id)} className="text-txtmuted hover:text-sell" data-testid={`jr-del-${e.id}`}><Trash size={13} /></button>
                  </div>
                </div>
                {e.notes && <p className="mono text-[11px] text-txtsec mt-1 whitespace-pre-wrap">{e.notes}</p>}
                {e.tags?.length > 0 && (
                  <div className="flex flex-wrap gap-1 mt-1">
                    {e.tags.map((t, i) => <span key={i} className="mono text-[10px] px-1.5 py-0.5 bg-volt/15 text-volt rounded-sm">{t}</span>)}
                  </div>
                )}
                {e.screenshot_ids?.length > 0 && (
                  <div className="flex gap-1 mt-2">
                    {e.screenshot_ids.map((id) => (
                      <a key={id} href={mediaUrl(id)} target="_blank" rel="noreferrer" className="block w-12 h-12 border border-white/10 rounded-sm overflow-hidden">
                        <img src={mediaUrl(id)} alt="attachment" className="w-full h-full object-cover" onError={(ev) => { ev.currentTarget.style.display = "none"; }} />
                      </a>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
