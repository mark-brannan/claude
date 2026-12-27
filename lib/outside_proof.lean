/-
Run by bin/outside-proof with `lean --run`, on the module and the declaration
named in its two arguments, a component a line. It prints one JSON object: the
axioms the declaration's proof comes down to, and every module it was read from.

It loads the compiled modules as data and runs nothing of theirs, not even an
initializer, and it walks the terms itself: Lean's own `#print axioms` may read
a list the module stored, which its author's code could have written.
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

def main (args : List String) : IO Unit := do
  let [mod, decl] := args.map toName | throw (.userError "two arguments: the module, the declaration")
  initSearchPath (← findSysroot)
  let env ← importModules #[{ module := mod }] {}
  let names := decl :: env.header.moduleNames.toList.map (mkPrivateNameCore · decl)
  let some found := names.find? env.constants.contains | throw (.userError s!"no declaration {decl} in {mod}")
  IO.println (Json.mkObj [
    ("axioms", toJson ((axiomsOf env found).map (·.toString))),
    ("modules", toJson (env.header.moduleNames.map (·.toString (escape := false))))]).compress
