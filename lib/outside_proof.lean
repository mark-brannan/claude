/-
Run by bin/outside-proof with `lean --run`, on the module and the declaration
named in its two arguments, a component a line. It prints one JSON object: the
axioms the declaration's proof comes down to, what kind of declaration it is,
and every module it was read from, each as the list of its name's components.

It imports the compiled modules with `loadExts := false`, so no `initialize`
block of theirs runs; a Lean release without that parameter fails to compile
this file, and the audit stops rather than trust it. It walks the terms itself:
Lean's own `#print axioms` may read a list the module stored, which its author's
code could have written.

What it cannot see: the `.olean` files it loads were written by the proof's own
build, which can write any bytes there. Lean checks a file's header, not the
objects in it, so a crafted file is not inert data, to this script or to
leanchecker.
-/
import Lean
open Lean

def toName (lines : String) : Name :=
  (lines.splitOn "\n").foldl .str .anonymous

partial def axiomsOf (env : Environment) (start : Name) : Array Name := Id.run do
  let mut seen : NameSet := ({} : NameSet).insert start
  let mut todo := #[start]
  let mut axioms := #[]
  while !todo.isEmpty do
    let n := todo.back!
    todo := todo.pop
    let some c := env.constants.find? n | continue
    if c matches .axiomInfo _ then axioms := axioms.push n
    let more := c.type.getUsedConstants
      ++ ((c.value? (allowOpaque := true)).map (·.getUsedConstants)).getD #[]
      ++ (match c with | .inductInfo v => v.ctors.toArray | _ => #[])
    for m in more do
      unless seen.contains m do
        seen := seen.insert m
        todo := todo.push m
  return axioms

/-- No extension is loaded, so a structure reads as an inductive here. -/
def kindOf : ConstantInfo → String
  | .thmInfo _ => "theorem" | .axiomInfo _ => "axiom" | .opaqueInfo _ => "opaque"
  | .inductInfo _ => "inductive" | .defnInfo _ => "definition" | _ => "other"

/-- A name's components, so that `A.«B.C»` and `A.B.C` stay two names. -/
def components (n : Name) : List String :=
  n.components.map fun c => match c with
    | .str _ s => s
    | .num _ k => toString k
    | .anonymous => ""

def main (args : List String) : IO Unit := do
  let [mod, decl] := args.map toName | throw (.userError "two arguments: the module, the declaration")
  initSearchPath (← findSysroot)
  let env ← importModules #[{ module := mod }] {} (loadExts := false)
  let names := decl :: env.header.moduleNames.toList.map (mkPrivateNameCore · decl)
  let some found := names.find? env.constants.contains | throw (.userError s!"no declaration {decl} in {mod}")
  let some info := env.constants.find? found | throw (.userError s!"no declaration {decl} in {mod}")
  IO.println (Json.mkObj [
    ("axioms", toJson ((axiomsOf env found).map (·.toString))),
    ("kind", kindOf info),
    ("modules", toJson (env.header.moduleNames.map components))]).compress
