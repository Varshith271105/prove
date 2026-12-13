/** A CodeMirror 6 editor for LaTeX (the stex mode). Loaded only with the Editor tab. No web workers, and its styles go
 * through the page's own style sheets, so it runs under the app's content security policy. Colours come from the
 * design tokens, so it follows the light and dark themes. */
import { HighlightStyle, StreamLanguage, syntaxHighlighting } from "@codemirror/language";
import { stex } from "@codemirror/legacy-modes/mode/stex";
import { EditorSelection, EditorState } from "@codemirror/state";
import { EditorView, keymap } from "@codemirror/view";
import { tags } from "@lezer/highlight";
import { basicSetup } from "codemirror";
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";

export interface CodeEditorHandle { goto: (line: number) => void; focus: () => void }

const latex = StreamLanguage.define(stex);
const colours = HighlightStyle.define([
  { tag: [tags.tagName, tags.keyword, tags.meta], color: "var(--code-keyword)", fontWeight: "550" },
  { tag: tags.comment, color: "var(--code-comment)", fontStyle: "italic" },
  { tag: [tags.atom, tags.string, tags.special(tags.variableName), tags.standard(tags.variableName)], color: "var(--code-string)" },
  { tag: tags.number, color: "var(--code-number)" },
  { tag: tags.bracket, color: "var(--code-bracket)" },
  { tag: tags.invalid, color: "var(--red)" },
]);
const look = EditorView.theme({
  "&": { backgroundColor: "var(--plane)", color: "var(--ink)" },
  ".cm-content": { caretColor: "var(--ink)" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--ink)" },
  ".cm-gutters": { backgroundColor: "var(--plane-2)", color: "var(--ink-3)", border: "none", borderRight: "1px solid var(--line)" },
  ".cm-activeLine": { backgroundColor: "var(--code-active)" },
  ".cm-activeLineGutter": { backgroundColor: "var(--code-active)", color: "var(--ink)" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, ::selection": { backgroundColor: "var(--ultra-soft)" },
  ".cm-selectionMatch": { backgroundColor: "var(--amber-soft)" },
  "&.cm-focused .cm-matchingBracket": { backgroundColor: "var(--ultra-soft)", outline: "1px solid var(--ultra-line)" },
  ".cm-panels": { backgroundColor: "var(--plane-2)", color: "var(--ink)", borderColor: "var(--line)" },
  ".cm-textfield": { backgroundColor: "var(--plane)", color: "var(--ink)", border: "1px solid var(--line-2)", borderRadius: "6px" },
  ".cm-button": { backgroundImage: "none", backgroundColor: "var(--plane)", color: "var(--ink)", border: "1px solid var(--line-2)", borderRadius: "6px" },
  ".cm-foldPlaceholder": { backgroundColor: "var(--plane-2)", color: "var(--ink-3)", border: "1px solid var(--line)" },
  ".cm-tooltip": { backgroundColor: "var(--plane)", color: "var(--ink)", border: "1px solid var(--line)" },
  ".cm-flash-line": { backgroundColor: "var(--amber-soft)" },
});

export const CodeEditor = forwardRef<CodeEditorHandle, {
  docKey: string; value: string; label: string; onChange: (text: string) => void; onSave: () => void; onCompile: () => void;
}>(function CodeEditor({ docKey, value, label, onChange, onSave, onCompile }, ref) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const calls = useRef({ onChange, onSave, onCompile });
  calls.current = { onChange, onSave, onCompile };

  const stateFor = (text: string) => EditorState.create({
    doc: text,
    extensions: [
      keymap.of([
        { key: "Mod-s", preventDefault: true, run: () => { calls.current.onSave(); return true; } },
        { key: "Mod-Enter", preventDefault: true, run: () => { calls.current.onCompile(); return true; } },
      ]),
      basicSetup,
      latex,
      syntaxHighlighting(colours),
      look,
      EditorView.lineWrapping,
      EditorView.contentAttributes.of({ "aria-label": label }),
      EditorView.updateListener.of((update) => { if (update.docChanged) calls.current.onChange(update.state.doc.toString()); }),
    ],
  });

  useEffect(() => {
    if (!host.current) return;
    view.current = new EditorView({ state: stateFor(value), parent: host.current });
    return () => { view.current?.destroy(); view.current = null; };
    // created once; a new file swaps the state below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // a different file, or its text replaced from outside (loaded, discarded): a fresh state, so undo stays per file
  useEffect(() => {
    const current = view.current;
    if (current && current.state.doc.toString() !== value) current.setState(stateFor(value));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docKey, value]);

  useImperativeHandle(ref, () => ({
    goto(line: number) {
      const current = view.current;
      if (!current) return;
      const target = current.state.doc.line(Math.min(Math.max(line, 1), current.state.doc.lines));
      current.dispatch({ selection: EditorSelection.cursor(target.from), effects: EditorView.scrollIntoView(target.from, { y: "center" }) });
      current.focus();
    },
    focus() { view.current?.focus(); },
  }), []);

  return <div className="cm-host" ref={host} />;
});
