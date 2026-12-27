/-
Read by bin/back-translate, which puts `import Lean` and the module under test
above this text and runs it with `lake env lean`. It writes one JSON object to
$BACK_TRANSLATE_OUT: the declaration as Lean elaborated it, its axioms, and
every definition of the project its meaning rests on. Proofs are not followed:
what a proof uses is no part of what a statement says.
-/
open Lean Elab Command Meta in
#eval show CommandElabM Unit from do
  let env ← getEnv
  let var (n : String) : CommandElabM String := return (← IO.getEnv n).getD ""
  let some target := (← var "BACK_TRANSLATE_DECL").splitOn "\n" |>.foldl (init := some Name.anonymous)
    (fun n s => n.map (Name.str · s)) | return
  let srcDirs := (← var "BACK_TRANSLATE_SRC").splitOn "\n" |>.filter (· ≠ "")
  let moduleOf (n : Name) : Name := match env.getModuleIdxFor? n with
    | some i => env.header.moduleNames[i.toNat]!
    | none => .anonymous
  -- A module is the project's when its source sits in one of the project's own folders.
  let sourceOf (m : Name) : CommandElabM (Option String) := do
    let rel := "/".intercalate (m.components.map (·.toString (escape := false))) ++ ".lean"
    for d in srcDirs do
      let p : System.FilePath := d ++ "/" ++ rel
      if ← p.pathExists then return some p.toString
    return none
  -- The step cap is lib/statement_record.lean's: bin/statement-record compares the two signatures.
  let pp (n : Name) (notation' : Bool) : CommandElabM String := liftTermElabM do
    withOptions (fun o => o.setBool `pp.numericTypes true |>.setBool `pp.coercions.types true
        |>.setBool `pp.deepTerms true |>.setBool `pp.notation notation'
        |> (Lean.pp.maxSteps.set · 1000000000000)) do
      return (← PrettyPrinter.ppSignature n).fmt.pretty 100
  let said (n : Name) : Name := (privateToUserName? n).getD n
  let kindOf (c : ConstantInfo) : String := match c with
    | .thmInfo _ => "theorem" | .axiomInfo _ => "axiom" | .opaqueInfo _ => "opaque"
    | .inductInfo _ => if isStructure env c.name then "structure" else "inductive"
    | .defnInfo _ => "definition" | _ => "other"
  let row (c : ConstantInfo) (src : Option String) : CommandElabM Json := do
    let range := (← findDeclarationRanges? c.name).map (·.range)  -- none: Lean generated it
    return Json.mkObj [
      ("name", (said c.name).toString), ("kind", kindOf c), ("signature", ← pp c.name true),
      ("file", src.getD ""), ("first", (range.map (·.pos.line)).getD 0), ("last", (range.map (·.endPos.line)).getD 0)]
  let out ← var "BACK_TRANSLATE_OUT"
  let some c := env.find? target <|> (env.header.moduleNames.toList.findSome? fun m => env.find? (mkPrivateNameCore m target))
    | IO.FS.writeFile out (Json.mkObj [("missing", target.toString)]).compress
  let mut seen : NameSet := ({} : NameSet).insert c.name
  let mut todo : List Name := []
  let mut rows : Array Json := #[]
  let mut library : Array String := #[]
  let mut hole := false
  -- What a constant's meaning uses: its type, and its body unless it is a proof.
  let uses (c : ConstantInfo) : Array Name := c.type.getUsedConstants ++ match c with
    | .defnInfo v => v.value.getUsedConstants
    | .opaqueInfo v => v.value.getUsedConstants
    | .inductInfo v => v.ctors.toArray
    | _ => #[]
  todo := (uses c).toList
  while !todo.isEmpty do
    let n :: rest := todo | break
    todo := rest
    if seen.contains n then continue
    seen := seen.insert n
    if n == ``sorryAx then hole := true
    let some d := env.find? n | continue
    let some src ← sourceOf (moduleOf n)
      | unless n.isInternal || isInstanceCore env n || d matches .ctorInfo _ | .recInfo _ do
          library := library.push n.toString
        continue
    if d matches .thmInfo _ then continue
    todo := (uses d).toList ++ todo
    -- A constructor or a field is shown inside its type, never on its own.
    if let .ctorInfo v := d then todo := v.induct :: todo; continue
    if let some p := env.getProjectionFnInfo? n then
      if let some (.ctorInfo v) := env.find? p.ctorName then todo := v.induct :: todo
      continue
    if (← findDeclarationRanges? n).isSome && !isAuxRecursor env n && !isNoConfusion env n && !(d matches .recInfo _) then
      rows := rows.push (← row d (some src))
  let axioms ← collectAxioms c.name
  let j := Json.mkObj [
    ("target", ← row c (← sourceOf (moduleOf c.name))), ("plain", ← pp c.name false), ("rests_on", Json.arr rows),
    ("library", toJson library), ("axioms", toJson (axioms.map (·.toString))), ("hole_in_meaning", hole)]
  IO.FS.writeFile out j.compress
