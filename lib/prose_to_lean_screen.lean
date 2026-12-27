/-
Read by bin/prose-to-lean, which runs it with `lake env lean` inside its
sandbox, never outside it: loading the file's imports may run their
initializers. It parses the file $PROSE_TO_LEAN_FILE with Lean's own parser,
after the imports and options of the setup `lake setup-file` gave for that file
($PROSE_TO_LEAN_SETUP), as a build would. Of the file, only the commands that
change what the parser reads next are elaborated: those $PROSE_TO_LEAN_ELAB
names (`namespace`, `section`, `end`, `open`, `set_option`), none of which holds
code. It writes one JSON object to $PROSE_TO_LEAN_OUT: a syntax tree for the
header and each command with the bytes it covers, every error, and
$PROSE_TO_LEAN_NONCE; then it exits at once, since freeing what it loaded takes
longer than the rest. It stops at the first error.
-/
import Lean

namespace ProseToLeanScreen
open Lean

/-- A syntax tree as JSON: a node is {"k": kind, "a": children}, a token its text, a name {"i": parts}. -/
partial def tree : Syntax → Json
  | .node _ k args => Json.mkObj [("k", k.toString), ("a", Json.arr (args.map tree))]
  | .atom _ v => Json.str v
  | .ident _ _ n _ => Json.mkObj [("i", toJson (n.components.map (·.toString (escape := false))))]
  | .missing => Json.null

end ProseToLeanScreen

open Lean Elab Parser ProseToLeanScreen in
#eval show IO Unit from do
  let var (n : String) : IO String := return (← IO.getEnv n).getD ""
  let file ← var "PROSE_TO_LEAN_FILE"
  let input ← IO.FS.readFile file
  let setup ← IO.ofExcept <| (Json.parse (← IO.FS.readFile (← var "PROSE_TO_LEAN_SETUP"))) >>= fromJson? (α := ModuleSetup)
  let elabOnly ← (·.splitOn "\n") <$> var "PROSE_TO_LEAN_ELAB"
  let inputCtx := mkInputContext input file
  let errors (log : MessageLog) : IO (Array Json) :=
    log.toArray.filter (·.severity == .error) |>.mapM fun m => return Json.str (← m.toString)
  -- As `lean` sets up a module from its setup (Lean.Elab.runFrontend, Lean.Language.Lean.process).
  let (header, ps, log) ← parseHeader inputCtx
  let header : HeaderSyntax := header
  setup.dynlibs.forM loadDynlib
  let opts := ({} : Options).mergeBy (fun _ _ h => h) setup.options.toOptions
  unsafe enableInitializersExecution
  let (env, log) ← processHeaderCore header.startPos (setup.imports?.getD header.imports)
    (strictOr setup.isModule header.isModule) opts log inputCtx (plugins := setup.plugins) (leakEnv := true)
    (mainModule := setup.name) (package? := setup.package?) (arts := setup.importArts) (headerStx? := header)
  let opts ← Language.Lean.reparseOptions opts
  let mut parsed := #[Json.mkObj [("start", 0), ("stop", ps.pos.byteIdx), ("syntax", tree header)]]
  let mut errs ← errors log
  let mut st := Command.mkState env {} opts
  let mut ps := ps
  repeat
    let scope := st.scopes.head!
    let pmctx := { env := st.env, options := scope.opts, currNamespace := scope.currNamespace, openDecls := scope.openDecls }
    let start := ps.pos
    let (stx, ps', log) := parseCommand inputCtx pmctx ps {}
    ps := ps'
    errs := errs ++ (← errors log)
    parsed := parsed.push (Json.mkObj [("start", start.byteIdx), ("stop", ps.pos.byteIdx), ("syntax", tree stx)])
    if isTerminalCommand stx || !log.toArray.isEmpty then break
    -- What changes the parser for the commands after it, as the build will elaborate it.
    if elabOnly.contains stx.getKind.toString then
      let ctx : Command.Context := { cmdPos := start, fileName := file, fileMap := inputCtx.fileMap, snap? := none, cancelTk? := none }
      match ← EIO.toIO' ((Command.elabCommandTopLevel stx ctx).run { st with messages := {} }) with
      | .error e => errs := errs.push (Json.str s!"{start.byteIdx}: {← e.toMessageData.toString}"); break
      | .ok ((), st') =>
        let said ← errors st'.messages
        st := { st' with messages := {} }
        unless said.isEmpty do
          errs := errs ++ said
          break
  IO.FS.writeFile (← var "PROSE_TO_LEAN_OUT") <| Json.compress <| Json.mkObj [
    ("nonce", ← var "PROSE_TO_LEAN_NONCE"), ("size", input.utf8ByteSize), ("commands", Json.arr parsed), ("errors", Json.arr errs)]
  IO.Process.exit 0
