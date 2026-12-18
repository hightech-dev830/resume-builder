"""The Profiles tab of a bot's dashboard: every candidate you bid for (common/profiles.py).

Left: the profiles (● = the one Apply / Collect / resumes use now), with New, Duplicate,
Import, Export, Delete and "Use this profile".
Right: the selected profile, like the Chrome extension:
  Personal     what application forms ask (contact, address, links, work, eligibility, self-ID)
  Experience   employers, titles, dates, locations (+ industry and real stack: not printed,
               evidence for the resume writer), description, example bullets; education
  Resume JSON  the whole base resume (basics, work, skills, education, languages)
  Preferences  profile name, template, PDF file name, stack flexibility, extra instructions

The app gives two hooks: can_switch() -> "" or why not (e.g. Apply is running), and
switched(pid) / deleted(pid) to reload its data.
"""
from __future__ import annotations

import copy
import json
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import profile_fields as pf
import profiles

WORK_FIELDS = [  # (key, label, kind, width)
    ("name", "Company", "entry", 30), ("position", "Title", "entry", 30),
    ("startDate", "Start (YYYY-MM)", "entry", 12), ("endDate", "End (YYYY-MM, empty = present)", "entry", 12),
    ("location", "Location", "entry", 30), ("industry", "Industry / product", "entry", 30),
    ("stack", "Real stack (comma-separated)", "entry", 64),
    ("context", "Context (one line under the company)", "entry", 64),
    ("description", "Description", "text", 3), ("highlights", "Example bullets (one per line)", "text", 5),
]
EDU_FIELDS = [
    ("institution", "School", "entry", 36), ("studyType", "Degree", "entry", 24),
    ("area", "Field of study", "entry", 24), ("startDate", "Start (YYYY-MM)", "entry", 12),
    ("endDate", "End (YYYY-MM)", "entry", 12),
]


def _scrollable(parent):
    """(outer frame, inner frame) with a vertical scrollbar and mouse-wheel scrolling."""
    outer = ttk.Frame(parent)
    canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0)
    sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    inner = ttk.Frame(canvas)
    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    win = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
    canvas.configure(yscrollcommand=sb.set)
    canvas.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")

    def wheel(e):
        canvas.yview_scroll(int(-e.delta / 120), "units")
    outer.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", wheel))
    outer.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))
    return outer, inner


class ProfilesTab:
    def __init__(self, notebook, log=print, can_switch=None, switched=None, deleted=None,
                 extra=(), title="  Profiles  "):
        self.log = log
        self.can_switch = can_switch or (lambda: "")
        self.switched = switched or (lambda pid: None)
        self.deleted = deleted or (lambda pid: None)
        self.extra = list(extra)          # bot-only personal fields [(key, label, hint, show)]
        self.q = queue.Queue()
        self.cur = None                   # the profile being edited (a copy)
        self._json_dirty = False
        self._switchers = []

        self.tab = ttk.Frame(notebook, padding=8)
        notebook.add(self.tab, text=title)
        split = ttk.PanedWindow(self.tab, orient="horizontal")
        split.pack(fill="both", expand=True)

        # ---- left: the list
        left = ttk.Frame(split, padding=(0, 0, 8, 0))
        ttk.Label(left, text="Profiles", style="H.TLabel").pack(anchor="w")
        ttk.Label(left, text="● = used by Apply, resumes and answers now.\nJob statuses are kept per profile.",
                  foreground="#666").pack(anchor="w", pady=(0, 4))
        self.list = ttk.Treeview(left, columns=("name", "email", "applied"), show="headings",
                                 selectmode="browse", height=12)
        for c, label, w in (("name", "Name", 150), ("email", "Email", 170), ("applied", "Applied", 60)):
            self.list.heading(c, text=label)
            self.list.column(c, width=w, anchor="w", stretch=c != "applied")
        self.list.tag_configure("active", foreground="#1a7f37", font=("Segoe UI Semibold", 9))
        self.list.bind("<<TreeviewSelect>>", lambda e: self._on_pick())
        self.list.bind("<Double-1>", lambda e: self.use_selected())
        # the buttons are packed first, at the bottom, so they always stay visible; the list takes
        # whatever height is left (a short window used to push them out of sight)
        btns = ttk.Frame(left)
        btns.pack(side="bottom", fill="x", pady=(6, 0))
        ttk.Button(btns, text="▶ Use this profile", style="Accent.TButton",
                   command=self.use_selected).pack(fill="x")
        row = ttk.Frame(btns)
        row.pack(fill="x", pady=(6, 0))
        for text, cmd in (("New", self.new), ("Duplicate", self.duplicate), ("Delete", self.delete)):
            ttk.Button(row, text=text, command=cmd).pack(side="left", expand=True, fill="x", padx=1)
        row = ttk.Frame(btns)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Import JSON…", command=self.import_file).pack(side="left", expand=True, fill="x", padx=1)
        ttk.Button(row, text="Export…", command=self.export_file).pack(side="left", expand=True, fill="x", padx=1)
        self.list.configure(height=4)     # a minimum; it grows to fill the space
        self.list.pack(fill="both", expand=True)
        split.add(left, weight=1)

        # ---- right: the editor
        right = ttk.Frame(split)
        head = ttk.Frame(right)
        head.pack(fill="x")
        self.head = ttk.Label(head, text="", style="H.TLabel")
        self.head.pack(side="left")
        self.saved = ttk.Label(head, text="", foreground="#1a7f37")
        self.saved.pack(side="left", padx=12)
        ttk.Button(head, text="Save profile", style="Accent.TButton", command=self.save).pack(side="right")
        self.inner = ttk.Notebook(right)
        self.inner.pack(fill="both", expand=True, pady=(6, 0))
        self.inner.bind("<<NotebookTabChanged>>", self._on_inner_tab)
        self._last_inner = 0
        self._build_personal()
        self._build_experience()
        self._build_json()
        self._build_prefs()
        split.add(right, weight=3)

        self.tab.after(150, self._poll)
        threading.Thread(target=self._load_templates, daemon=True).start()
        self.reload()

    # ------------------------------------------------------------ pages

    def _build_personal(self):
        page = ttk.Frame(self.inner, padding=6)
        self.inner.add(page, text="  Personal  ")
        ttk.Label(page, foreground="#666", wraplength=760, text=(
            "What application forms ask. Questions that match a field here are answered from it "
            "(and never listed in Answers); the AI also sees all of it when it answers the rest.")).pack(anchor="w")
        form, self.p_entries = pf.profile_ui(page, {}, extra=self.extra, width=48)
        form.pack(fill="both", expand=True, pady=(4, 0))

    def _build_experience(self):
        page = ttk.Frame(self.inner, padding=6)
        self.inner.add(page, text="  Experience  ")
        ttk.Label(page, foreground="#666", wraplength=760, text=(
            "Employer, dates and location are printed exactly as entered. Industry and Real stack "
            "are not printed: the resume writer uses them as evidence of what each job really "
            "involved (see Preferences → Stack flexibility).")).pack(anchor="w")
        outer, self.exp = _scrollable(page)
        outer.pack(fill="both", expand=True, pady=(4, 0))
        self.work_cards, self.edu_cards = [], []

    def _build_json(self):
        page = ttk.Frame(self.inner, padding=6)
        self.inner.add(page, text="  Resume JSON  ")
        bar = ttk.Frame(page)
        bar.pack(fill="x")
        ttk.Label(bar, foreground="#666", text=(
            "The whole base resume: basics (headline, summary, links), work, skills, education, "
            "languages. The AI tailors it per job.")).pack(side="left")
        ttk.Button(bar, text="Check / format JSON", command=self._format_json).pack(side="right")
        self.json_box = ScrolledText(page, wrap="none", font=("Consolas", 9), undo=True)
        self.json_box.pack(fill="both", expand=True, pady=(4, 0))
        self.json_box.bind("<<Modified>>", self._json_modified)

    def _build_prefs(self):
        page = ttk.Frame(self.inner, padding=10)
        self.inner.add(page, text="  Preferences  ")
        g = ttk.Frame(page)
        g.pack(fill="x")
        ttk.Label(g, text="Profile name").grid(row=0, column=0, sticky="w", pady=3)
        self.pr_name = ttk.Entry(g, width=40)
        self.pr_name.grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(g, text="Default template").grid(row=1, column=0, sticky="w", pady=3)
        self.pr_template = ttk.Combobox(g, width=24, state="readonly")
        self.pr_template.grid(row=1, column=1, sticky="w", padx=8)
        ttk.Label(g, text="PDF file name").grid(row=2, column=0, sticky="w", pady=3)
        fb = ttk.Frame(g)
        fb.grid(row=2, column=1, sticky="w", padx=8)
        self.pr_file = ttk.Entry(fb, width=24)
        self.pr_file.pack(side="left")
        ttk.Label(fb, text="_Resume.pdf   (empty = from the name)", foreground="#777").pack(side="left")
        ttk.Label(page, text="Stack flexibility", font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(12, 2))
        self.pr_stack = tk.StringVar(value="adjacent")
        for key, text in profiles.STACK_MODES.items():
            ttk.Radiobutton(page, text=text, value=key, variable=self.pr_stack).pack(anchor="w", padx=6)
        ttk.Label(page, text="Extra instructions for the resume writer",
                  font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(12, 2))
        self.pr_instr = ScrolledText(page, height=6, wrap="word", font=("Segoe UI", 9))
        self.pr_instr.pack(fill="x")
        ttk.Label(page, foreground="#777", text=(
            'e.g. "Always lead with backend work; keep the summary to 3 sentences." '
            "Added to the bot's resume prompt (Resume tab) for this profile only.")).pack(anchor="w")

    def _load_templates(self):
        try:
            import resume_settings as rs
            ids = [t["id"] for t in rs.defaults()["templates"]]
        except Exception:
            ids = ["kevin", "professional"]
        self.q.put(lambda: self.pr_template.config(values=ids))

    def _poll(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.tab.after(150, self._poll)

    # ------------------------------------------------------------ list

    def reload(self, select=None):
        try:
            ps = profiles.all_profiles()
            act = profiles.active_id()
        except Exception as e:
            messagebox.showerror("Profiles", f"Profiles could not be loaded:\n{e}")
            return
        applied = self._applied_counts()
        self.list.delete(*self.list.get_children())
        for p in ps:
            mark = "● " if p["id"] == act else "    "
            self.list.insert("", "end", iid=p["id"], tags=("active",) if p["id"] == act else (),
                             values=(mark + p["name"], p["personal"].get("email", ""),
                                     applied.get(p["id"], 0)))
        pick = select or (self.cur and self.cur["id"]) or act
        if pick in self.list.get_children():
            self.list.selection_set(pick)
            self.list.see(pick)
        for cb in self._switchers:
            self._fill_switcher(cb, ps, act)

    def _applied_counts(self):
        try:
            import db
            import profile_state
            conn = db.connect()
            try:
                return profile_state.counts(conn)
            finally:
                conn.close()
        except Exception:
            return {}

    def _on_pick(self):
        sel = self.list.selection()
        if not sel or (self.cur and sel[0] == self.cur["id"]):
            return
        if self.cur and self._dirty() and not messagebox.askyesno(
                "Unsaved changes", f"Discard the unsaved changes of \"{self.cur['name']}\"?"):
            self.list.selection_set(self.cur["id"])
            return
        p = profiles.get(sel[0])
        if p:
            self._show(p)

    # ------------------------------------------------------------ quick switch (app header)

    def switcher(self, parent):
        """A combobox that switches the active profile (for the app header)."""
        cb = ttk.Combobox(parent, state="readonly", width=22)
        cb.bind("<<ComboboxSelected>>", lambda e: self._switch_from(cb))
        self._switchers.append(cb)
        try:
            self._fill_switcher(cb, profiles.all_profiles(), profiles.active_id())
        except Exception:
            pass
        return cb

    @staticmethod
    def _fill_switcher(cb, ps, act):
        cb._ids = [p["id"] for p in ps]
        cb["values"] = [p["name"] for p in ps]
        if act in cb._ids:
            cb.current(cb._ids.index(act))

    def _switch_from(self, cb):
        i = cb.current()
        if i >= 0:
            self.activate(cb._ids[i])

    # ------------------------------------------------------------ show / collect

    def _show(self, p):
        self.cur = copy.deepcopy(p)
        self.head.config(text=p["name"])
        self.saved.config(text="")
        for k, e in self.p_entries.items():
            e.delete(0, "end")
            e.insert(0, str(p["personal"].get(k) or ""))
        self._show_experience()
        self._set_json(p["resume"])
        self.pr_name.delete(0, "end")
        self.pr_name.insert(0, p["name"])
        self.pr_template.set(p["prefs"].get("template") or "kevin")
        self.pr_file.delete(0, "end")
        self.pr_file.insert(0, p["prefs"].get("file_base") or "")
        self.pr_stack.set(p["prefs"].get("stack_mode") or "adjacent")
        self.pr_instr.delete("1.0", "end")
        self.pr_instr.insert("1.0", p["prefs"].get("instructions") or "")
        self._snapshot = json.dumps(self._collect(quiet=True) or {}, sort_keys=True)

    def _dirty(self):
        try:
            return json.dumps(self._collect(quiet=True) or {}, sort_keys=True) != self._snapshot
        except Exception:
            return True

    def _collect(self, quiet=False):
        """The edited profile from all pages, or None (with a message) when it is not valid."""
        if not self.cur:
            return None
        p = copy.deepcopy(self.cur)
        p["personal"] = {**p["personal"], **{k: e.get().strip() for k, e in self.p_entries.items()}}
        idx = self.inner.index(self.inner.select()) if self.inner.select() else 0
        if idx == 2 or self._json_dirty:          # the JSON page is the newest edit
            resume, err = self._parse_json()
            if err:
                if not quiet:
                    messagebox.showerror("Resume JSON", err)
                    self.inner.select(2)
                return None
            p["resume"] = resume
        else:
            p["resume"] = self._experience_into(p["resume"])
        p["name"] = self.pr_name.get().strip() or p["name"]
        p["prefs"] = {**p["prefs"], "template": self.pr_template.get() or "kevin",
                      "file_base": self.pr_file.get().strip(), "stack_mode": self.pr_stack.get(),
                      "instructions": self.pr_instr.get("1.0", "end").strip()}
        return p

    # ---- experience cards

    def _show_experience(self):
        for w in self.exp.winfo_children():
            w.destroy()
        self.work_cards, self.edu_cards = [], []
        ttk.Label(self.exp, text="Work", style="H.TLabel").pack(anchor="w")
        self.work_box = ttk.Frame(self.exp)
        self.work_box.pack(fill="x")
        for w in self.cur["resume"].get("work") or []:
            self._add_card(self.work_box, self.work_cards, WORK_FIELDS, w)
        ttk.Button(self.exp, text="+ Add job", command=lambda: self._add_card(
            self.work_box, self.work_cards, WORK_FIELDS, {})).pack(anchor="w", pady=(4, 12))
        ttk.Label(self.exp, text="Education", style="H.TLabel").pack(anchor="w")
        self.edu_box = ttk.Frame(self.exp)
        self.edu_box.pack(fill="x")
        for e in self.cur["resume"].get("education") or []:
            self._add_card(self.edu_box, self.edu_cards, EDU_FIELDS, e)
        ttk.Button(self.exp, text="+ Add school", command=lambda: self._add_card(
            self.edu_box, self.edu_cards, EDU_FIELDS, {})).pack(anchor="w", pady=(4, 12))

    def _add_card(self, box, cards, fields, data):
        card = ttk.LabelFrame(box, text=f"  {data.get('name') or data.get('institution') or 'New'}  ", padding=8)
        card.pack(fill="x", pady=4)
        widgets = {}
        top = ttk.Frame(card)
        top.grid(row=0, column=0, columnspan=2, sticky="e")
        ttk.Button(top, text="↑", width=3, command=lambda: self._move_up(box, cards, entry)).pack(side="left")
        ttk.Button(top, text="Remove", command=lambda: self._remove(box, cards, entry)).pack(side="left", padx=4)
        r, c = 1, 0                       # two columns; long fields take a whole row
        for key, label, kind, size in fields:
            wide = kind == "text" or size > 40
            if wide and c:
                r, c = r + 2, 0
            ttk.Label(card, text=label).grid(row=r, column=c, columnspan=2 if wide else 1,
                                             sticky="w", pady=(4, 0), padx=(0, 10))
            v = data.get(key)
            if kind == "text":
                w = tk.Text(card, height=size, wrap="word", font=("Segoe UI", 9))
                w.insert("1.0", "\n".join(v) if isinstance(v, list) else str(v or ""))
            else:
                w = ttk.Entry(card)
                w.insert(0, ", ".join(v) if isinstance(v, list) else str(v or ""))
            w.grid(row=r + 1, column=c, columnspan=2 if wide else 1, sticky="ew", padx=(0, 10))
            widgets[key] = w
            if wide or c:
                r, c = r + 2, 0
            else:
                c = 1
        for i in range(2):
            card.columnconfigure(i, weight=1)
        entry = {"frame": card, "widgets": widgets, "data": dict(data), "fields": fields}
        cards.append(entry)
        return entry

    def _remove(self, box, cards, entry):
        entry["frame"].destroy()
        cards.remove(entry)

    def _move_up(self, box, cards, entry):
        i = cards.index(entry)
        if i == 0:
            return
        cards[i - 1], cards[i] = cards[i], cards[i - 1]
        for e in cards:
            e["frame"].pack_forget()
        for e in cards:
            e["frame"].pack(fill="x", pady=4)

    @staticmethod
    def _card_value(entry):
        out = dict(entry["data"])         # keeps fields not shown here (e.g. url, keywords)
        for key, _label, kind, _size in entry["fields"]:
            w = entry["widgets"][key]
            v = w.get("1.0", "end").strip() if kind == "text" else w.get().strip()
            if key == "highlights":
                out[key] = [ln.strip().lstrip("•-* ").strip() for ln in v.splitlines() if ln.strip()]
            elif key == "stack":
                out[key] = [s.strip() for s in v.split(",") if s.strip()]
            else:
                out[key] = v
            if out[key] in ("", []) and key not in ("name", "position", "institution"):
                out.pop(key)
        return out

    def _experience_into(self, resume):
        r = copy.deepcopy(resume)
        r["work"] = [self._card_value(e) for e in self.work_cards]
        r["education"] = [v for v in (self._card_value(e) for e in self.edu_cards)
                          if v.get("institution") or v.get("studyType") or v.get("area")]
        return r

    # ---- JSON page

    def _set_json(self, resume):
        self.json_box.delete("1.0", "end")
        self.json_box.insert("1.0", json.dumps(resume, indent=2, ensure_ascii=False))
        self.json_box.edit_modified(False)
        self._json_dirty = False

    def _json_modified(self, _e=None):
        if self.json_box.edit_modified():
            self._json_dirty = True

    def _parse_json(self):
        try:
            data = json.loads(self.json_box.get("1.0", "end"))
        except json.JSONDecodeError as e:
            return None, f"Not valid JSON: {e.msg} (line {e.lineno}, column {e.colno})"
        if not isinstance(data, dict):
            return None, "The resume must be a JSON object { ... }"
        return data, None

    def _format_json(self):
        data, err = self._parse_json()
        if err:
            messagebox.showwarning("Resume JSON", err)
            return
        self._set_json(data)
        self._json_dirty = True
        problem = profiles.check_resume(data)
        self.saved.config(text=f"⚠ {problem}" if problem else "Resume JSON is valid.",
                          foreground="#c62828" if problem else "#1a7f37")

    def _on_inner_tab(self, _e=None):
        """Keep Experience and Resume JSON in step when you move between them."""
        if not self.cur:
            return
        new = self.inner.index(self.inner.select())
        old, self._last_inner = self._last_inner, new
        if old == 1 and new != 1:                       # left Experience
            self.cur["resume"] = self._experience_into(self.cur["resume"])
            self._set_json(self.cur["resume"])
        elif old == 2 and new != 2 and self._json_dirty:  # left Resume JSON after editing it
            data, err = self._parse_json()
            if err:
                messagebox.showerror("Resume JSON", err + "\n\nFix it before leaving this page.")
                self._last_inner = 2
                self.inner.select(2)
                return
            self.cur["resume"] = data
            self._json_dirty = False
            self._show_experience()

    # ------------------------------------------------------------ actions

    def save(self):
        p = self._collect()
        if not p:
            return None
        if not p["personal"].get("name") and not (p["personal"].get("first_name") and p["personal"].get("last_name")):
            if not messagebox.askyesno("Save profile", "This profile has no Full name yet. Save anyway?"):
                return None
        p = profiles.sync_basics(p)
        problem = profiles.check_resume(p["resume"])
        try:
            saved = profiles.save(p)
        except Exception as e:
            messagebox.showerror("Not saved", str(e))
            return None
        self.reload(select=saved["id"])
        self._show(saved)
        self.saved.config(text="✓ Saved" + (f"  ·  ⚠ resume: {problem}" if problem else ""),
                          foreground="#b26a00" if problem else "#1a7f37")
        self.log(f"✓ Profile \"{saved['name']}\" saved.\n")
        if saved["id"] == profiles.active_id():
            self.switched(saved["id"])     # the app reloads My profile / the base resume
        return saved

    def new(self):
        name = _ask(self.tab, "New profile", "Name of the new profile (the candidate):")
        if not name:
            return
        p = profiles.empty_profile(name)
        p["personal"]["name"] = name
        p["browser"] = None
        saved = profiles.save(p)
        self.cur = None
        self.reload(select=saved["id"])
        self._show(saved)
        self.inner.select(0)

    def duplicate(self):
        if not self.cur:
            return
        saved = profiles.duplicate(self.cur["id"])
        self.cur = None
        self.reload(select=saved["id"])
        self._show(saved)
        self.inner.select(3)

    def delete(self):
        if not self.cur:
            return
        if self.cur["id"] == profiles.active_id():
            messagebox.showinfo("Delete", "This profile is in use. Use another profile first.")
            return
        if not messagebox.askyesno("Delete profile", f"Delete \"{self.cur['name']}\"?\n\n"
                                   "Its job statuses on this computer are deleted too. "
                                   "Resumes already made stay in their folders."):
            return
        pid = self.cur["id"]
        try:
            profiles.delete(pid)
            self.deleted(pid)
        except Exception as e:
            messagebox.showerror("Delete", str(e))
            return
        self.cur = None
        self.reload()
        self._on_pick()

    def import_file(self):
        f = filedialog.askopenfilename(title="Import profile", filetypes=[("JSON", "*.json"), ("All", "*.*")])
        if not f:
            return
        try:
            with open(f, encoding="utf-8") as fh:
                saved = profiles.import_json(json.load(fh))
        except Exception as e:
            messagebox.showerror("Import", f"Could not import {f}:\n{e}")
            return
        self.cur = None
        self.reload(select=saved["id"])
        self._show(saved)
        self.log(f"✓ Imported profile \"{saved['name']}\".\n")

    def export_file(self):
        if not self.cur:
            return
        f = filedialog.asksaveasfilename(title="Export profile", defaultextension=".json",
                                         initialfile=f"{profiles.slug(self.cur['name'])}.json",
                                         filetypes=[("JSON", "*.json")])
        if not f:
            return
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(profiles.export_json(self.cur["id"]), fh, indent=2, ensure_ascii=False)
        self.log(f"✓ Exported \"{self.cur['name']}\" to {f}\n")

    def use_selected(self):
        sel = self.list.selection()
        if sel:
            self.activate(sel[0])

    def activate(self, pid):
        if pid == profiles.active_id():
            return
        why = self.can_switch()
        if why:
            messagebox.showinfo("Switch profile", why)
            self.reload()
            return
        if self.cur and self.cur["id"] == pid and self._dirty():
            if not self.save():
                self.reload()
                return
        p = profiles.get(pid)
        problem = profiles.check_resume(p["resume"]) if p else "unknown profile"
        if problem and not messagebox.askyesno(
                "Switch profile", f"\"{p['name'] if p else pid}\": base resume — {problem}.\n\n"
                "Resumes need it. Switch anyway?"):
            self.reload()
            return
        profiles.set_active(pid)
        try:
            self.switched(pid)
        finally:
            self.reload(select=pid)
        self.log(f"▶ Now bidding as \"{p['name']}\".\n")


    def focus_field(self, key):
        """Show the ACTIVE profile's Personal page with field `key` selected."""
        act = profiles.active_id()
        if not self.cur or self.cur["id"] != act:
            self.reload(select=act)
            p = profiles.get(act)
            if p:
                self._show(p)
        self.inner.select(0)
        e = self.p_entries.get(key)
        if e:
            e.focus_set()
            e.select_range(0, "end")


class ProfilesMixin:
    """For a bot's App: the Profiles tab, the header switcher and what a switch reloads.
    The App defines reload_after_profile_change() (answer bank, jobs board, Resume tab)."""

    def _profiles_tab(self, extra=()):
        self.profiles_tab = ProfilesTab(self.tabs, log=lambda t: self.log(t),
                                        can_switch=self._profile_can_switch,
                                        switched=self._profile_switched,
                                        deleted=self._profile_deleted, extra=extra)

    def _profile_switcher(self, parent):
        """'Profile: [name ▾]' for the header; filled once the Profiles tab exists."""
        box = ttk.Frame(parent)
        ttk.Label(box, text="Profile:", style="Stat.TLabel").pack(side="left")
        self._switcher_box = box
        return box

    def _attach_switcher(self):
        box = getattr(self, "_switcher_box", None)
        if box is not None:
            self.profiles_tab.switcher(box).pack(side="left", padx=(4, 0))

    def _profile_can_switch(self):
        proc = getattr(self, "proc", None)
        if proc is not None and proc.poll() is None:
            return ("Something is running now (" + (getattr(self, "proc_label", "") or "a task") +
                    "). Stop it or let it finish, then switch the profile.")
        return ""

    def _profile_switched(self, pid):
        import profile_state
        try:
            self.flush_pending_answers(reason="profile switch")
        except Exception:
            pass
        profile_state.ensure(self.conn, pid, say=lambda t: self.log(t + "\n"))
        self.reload_after_profile_change()

    def _profile_deleted(self, pid):
        import profile_state
        profile_state.forget(self.conn, pid)


def _ask(parent, title, prompt):
    from tkinter import simpledialog
    v = simpledialog.askstring(title, prompt, parent=parent)
    return (v or "").strip()
