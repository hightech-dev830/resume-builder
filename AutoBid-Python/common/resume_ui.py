"""The Resume tab of a bot's dashboard: everything its tailored resumes are made from.

Saved in resume_settings-<bot>.json (common/resume_settings.py), used only by this bot:
  - Resume prompt          what the tailored resume should say
  - Cover letter prompt
  - Question prompt        how the application questions are answered (from the tailored resume)
  - JSON structure         (read only) the output rules + JSON schema the AI must return
  - Output folder of the PDFs
The base resume, template and PDF file name belong to each profile (Profiles tab).
"""
from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import resume_settings as rs


class ResumeTab:
    def __init__(self, notebook, log=print, title="  Resume  "):
        self.log = log
        self.q = queue.Queue()
        self.defaults = None
        self.tab = ttk.Frame(notebook, padding=8)
        notebook.add(self.tab, text=title)

        top = ttk.Frame(self.tab)
        top.pack(fill="x")
        ttk.Label(top, text="Base resume, template and PDF file name: per profile (Profiles tab).",
                  foreground="#777").grid(row=0, column=0, columnspan=5, sticky="w")
        ttk.Label(top, text="Output folder").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.out_dir = ttk.Entry(top, width=70)
        self.out_dir.grid(row=1, column=1, columnspan=4, sticky="ew", padx=(6, 4), pady=(6, 0))
        ttk.Button(top, text="Browse…", command=self._browse).grid(row=1, column=5, sticky="w", pady=(6, 0))
        top.columnconfigure(4, weight=1)
        ttk.Button(top, text="Save resume settings", style="Accent.TButton",
                   command=self.save).grid(row=0, column=6, rowspan=2, sticky="e", padx=(16, 0))
        self.status = ttk.Label(self.tab, text="loading …", foreground="#666")
        self.status.pack(anchor="w", pady=(6, 4))

        self.inner = ttk.Notebook(self.tab)
        self.inner.pack(fill="both", expand=True)
        self.prompt = self._text_page("Resume prompt", "prompt",
                                      "What the tailored resume should say. The JSON output rules "
                                      "(see JSON structure) are added after it automatically.")
        self.cover = self._text_page("Cover letter prompt", "cover_prompt",
                                     "How the cover letter is written (from the tailored resume + the job).")
        self.answer = self._text_page("Question prompt", "answer_prompt",
                                      "How the application questions are answered. After the resume is made, "
                                      "the AI gets this prompt + My profile + the tailored resume JSON + the job "
                                      "+ the questions, and answers them all in one call.")
        page = ttk.Frame(self.inner, padding=6)
        self.inner.add(page, text="JSON structure (read only)")
        ttk.Label(page, foreground="#666", wraplength=900, text=(
            "What the AI must return for each job (output rules + JSON schema of the bot's resume "
            "engine). The answer is merged into the profile's base resume JSON, rendered with the "
            "profile's template and saved as <folder>/<bot>/<profile>/<date>/<Company>/<Role>/"
            "<file name>_Resume.pdf + resume.json.")
        ).pack(anchor="w")
        self.schema = ScrolledText(page, wrap="none", font=("Consolas", 9), height=10)
        self.schema.pack(fill="both", expand=True, pady=(4, 0))

        self.tab.after(150, self._poll)
        self.reload()

    # ------------------------------------------------------------ building

    def _text_page(self, title, key, note, mono=False):
        page = ttk.Frame(self.inner, padding=6)
        self.inner.add(page, text=title)
        bar = ttk.Frame(page)
        bar.pack(fill="x")
        ttk.Label(bar, text=note, foreground="#666", wraplength=760).pack(side="left")
        ttk.Button(bar, text="Built-in default", command=lambda: self._default(key)).pack(side="right")
        box = ScrolledText(page, wrap="none" if mono else "word",
                           font=("Consolas", 9) if mono else ("Segoe UI", 9), undo=True)
        box.pack(fill="both", expand=True, pady=(4, 0))
        return box

    @staticmethod
    def _set(box, text, readonly=False):
        box.config(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", text)
        box.edit_modified(False)
        if readonly:
            box.config(state="disabled")

    def _browse(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get() or None, title="Folder for the resumes")
        if d:
            self.out_dir.delete(0, "end")
            self.out_dir.insert(0, d)

    def _poll(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.tab.after(150, self._poll)

    # ------------------------------------------------------------ load / save

    def reload(self):
        self.status.config(text="loading …")

        def work():
            try:
                d = rs.defaults()
                s = rs.load()
                self.q.put(lambda: self._show(d, s))
            except Exception as e:
                msg = f"Could not load the resume settings: {str(e)[:300]}"
                self.q.put(lambda: self.status.config(text=msg, foreground="#c62828"))
        threading.Thread(target=work, daemon=True).start()

    def _show(self, d, s):
        self.defaults = d
        self.out_dir.delete(0, "end")
        self.out_dir.insert(0, s["output_dir"])
        self._set(self.prompt, s["prompt"])
        self._set(self.cover, s["cover_prompt"])
        self._set(self.answer, s["answer_prompt"])
        self._set(self.schema, d["rules"].strip() + "\n\n" + json.dumps(d["schema"], indent=2), readonly=True)
        self.status.config(text=f"Saved in {rs.path().name} — used only by this bot. Profile now: "
                                f"{s.get('profile_name') or '-'}", foreground="#666")

    def _default(self, key):
        if not self.defaults:
            return
        box, value = {
            "prompt": (self.prompt, self.defaults["prompt"]),
            "cover_prompt": (self.cover, self.defaults["coverPrompt"]),
            "answer_prompt": (self.answer, rs.DEFAULT_ANSWER_PROMPT),
        }[key]
        if messagebox.askyesno("Built-in default", "Replace the text with the built-in default?\n"
                                                   "(Nothing is saved until you press Save.)"):
            self._set(box, value)
            box.edit_modified(True)

    def save(self):
        prompt = self.prompt.get("1.0", "end").strip()
        if len(prompt) < 50:
            messagebox.showerror("Not saved", "The resume prompt is (almost) empty.")
            self.inner.select(0)
            return
        try:
            rs.save({
                "prompt": prompt,
                "cover_prompt": self.cover.get("1.0", "end").strip(),
                "answer_prompt": self.answer.get("1.0", "end").strip() or rs.DEFAULT_ANSWER_PROMPT,
                "output_dir": self.out_dir.get().strip() or str(rs.DEFAULT_DIR),
            })
        except Exception as e:
            messagebox.showerror("Not saved", str(e))
            return
        for box in (self.prompt, self.cover, self.answer):
            box.edit_modified(False)
        self.status.config(text=f"✓ Saved in {rs.path().name} — the next resume uses it.", foreground="#1a7f37")
        self.log(f"✓ Resume settings saved ({rs.path().name}).\n")
