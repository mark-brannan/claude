/-
Read by bin/statement-record, which puts `import Lean` and a package's library
roots above this text and runs it with `lake env lean`. It writes one JSON
object to $STATEMENT_RECORD_OUT: every theorem written in the package's own
source, with what Lean elaborated it to, its axioms, and every definition of
the package its meaning rests on. Proofs are not followed: what a proof uses is
no part of what a statement says. Beside what reads well, each theorem and
definition is given as `plain`, printed in full (`pp.all`, proofs left out):
two meanings can read alike. A notation folds back over what it now stands for;
field notation gives `a.le b` for `Nat.le` and `Int.le` alike; an argument or a
bound variable's type goes unsaid. The walk is lib/back_translate.lean's, for
every theorem at once, so one Lean process reads a whole package.
-/
open Lean Elab Command Meta in
#eval show CommandElabM Unit from do
  let env ← getEnv
  let var (n : String) : CommandElabM String := return (← IO.getEnv n).getD ""
  let roots := (← var "STATEMENT_RECORD_ROOTS").splitOn "\n" |>.filter (· ≠ "") |>.map String.toName
  let srcDirs := (← var "STATEMENT_RECORD_SRC").splitOn "\n" |>.filter (· ≠ "")
  let moduleOf (n : Name) : Name := match env.getModuleIdxFor? n with
    | some i => env.header.moduleNames[i.toNat]!
    | none => .anonymous
  -- A module is the package's when its source sits in one of the package's own folders.
  let sourceOf (m : Name) : CommandElabM (Option String) := do
    let rel := "/".intercalate (m.components.map (·.toString (escape := false))) ++ ".lean"
    for d in srcDirs do
      let p : System.FilePath := d ++ "/" ++ rel
      if ← p.pathExists then return some p.toString
    return none
  -- No step cap in reach: text past one prints as `⋯`, just as a proof left out does, and two meanings would pass for one.
  let printing {α} (opts : Options → Options) (act : MetaM α) : CommandElabM α := liftTermElabM do
    withOptions (fun o => opts o |>.setBool `pp.deepTerms true |> (Lean.pp.maxSteps.set · 1000000000000)) act
  let pp (n : Name) : CommandElabM String :=
    printing (·.setBool `pp.numericTypes true |>.setBool `pp.coercions.types true) do
      return (← PrettyPrinter.ppSignature n).fmt.pretty 100
  let said (n : Name) : Name := (privateToUserName? n).getD n
  -- Matchers and recursion helpers are put in place: their names move with unrelated code,
  -- and `pp.all` prints a match as its matcher's name, without the patterns.
  -- PrettyPrinter.ppExpr throws where Meta.ppExpr would print one same sentence for every term it could not.
  let full (e : Expr) : CommandElabM String :=
    printing (·.setBool `pp.all true |>.setBool `pp.proofs false) do
      return (← PrettyPrinter.ppExpr (← Meta.deltaExpand e (·.isInternalDetail))).pretty 100
  -- A constant in full: its type, then its body, or its constructors' types.
  let plain (c : ConstantInfo) : CommandElabM String := try
    let more ← match c with
      | .defnInfo v => pure [← full v.value]
      | .inductInfo v => v.ctors.mapM fun n => do return s!"{said n} : {← full (← getConstInfo n).type}"
      | _ => pure []
    return "\n".intercalate (s!"{said c.name} : {← full c.type}" :: more)
  catch e => throwError "{said c.name} cannot be printed: {e.toMessageData}"
  let range (n : Name) : CommandElabM (Nat × Nat) := do
    let r := (← findDeclarationRanges? n).map (·.range)
    return ((r.map (·.pos.line)).getD 0, (r.map (·.endPos.line)).getD 0)
  -- What a constant's meaning uses: its type, and its body unless it is a proof.
  let uses (c : ConstantInfo) : Array Name := c.type.getUsedConstants ++ match c with
    | .defnInfo v => v.value.getUsedConstants
    | .opaqueInfo v => v.value.getUsedConstants
    | .inductInfo v => v.ctors.toArray
    | _ => #[]
  let mut out : Array Json := #[]
  for (mod, data) in env.header.moduleNames.zip env.header.moduleData do
    unless roots.any (·.isPrefixOf mod) do continue
    let some file ← sourceOf mod | continue
    for c in data.constants do
      unless c matches .thmInfo _ do continue
      if (said c.name).isInternal || (← findDeclarationRanges? c.name).isNone then continue
      let mut seen : NameSet := ({} : NameSet).insert c.name
      let mut todo : List Name := (uses c).toList
      let mut rests : Array Json := #[]
      while !todo.isEmpty do
        let n :: rest := todo | break
        todo := rest
        if seen.contains n then continue
        seen := seen.insert n
        let some d := env.find? n | continue
        let some src ← sourceOf (moduleOf n) | continue
        if d matches .thmInfo _ then continue
        todo := (uses d).toList ++ todo
        if let .ctorInfo v := d then todo := v.induct :: todo; continue
        if let some p := env.getProjectionFnInfo? n then
          if let some (.ctorInfo v) := env.find? p.ctorName then todo := v.induct :: todo
          continue
        if (← findDeclarationRanges? n).isSome && !isAuxRecursor env n && !isNoConfusion env n && !(d matches .recInfo _) then
          let (first, last) ← range n
          rests := rests.push (Json.mkObj [("name", (said n).toString), ("file", src), ("first", first), ("last", last), ("plain", ← plain d)])
      let (first, last) ← range c.name
      let axioms ← collectAxioms c.name
      out := out.push (Json.mkObj [
        ("name", (said c.name).toString), ("module", mod.toString), ("signature", ← pp c.name), ("plain", ← plain c),
        ("file", file), ("first", first), ("last", last),
        ("axioms", toJson (axioms.map (·.toString))), ("rests_on", Json.arr rests)])
  IO.FS.writeFile (← var "STATEMENT_RECORD_OUT") (Json.mkObj [("theorems", Json.arr out)]).compress
