"""
IDS Split Node — Filter IDS files by specification, applicability, or requirement.

Accepts an IDS file path and a list of filter strings (entity types, spec names,
property set names, property names, material values, etc.), and outputs a valid
filtered IDS file retaining only the matched specifications and requirements.
"""
import sys
import json
import copy
from typing import List, Dict, Any, Optional, Set
from ifctester import ids
from ifctester.facet import Restriction

FIXTURES = "/Users/hvv/Desktop/eval-cases/fixtures"


# ═══════════════════════════════════════════════════════════════
# IDS SPLIT NODE
# ═══════════════════════════════════════════════════════════════

class IDSSplitNode:
    """
    Function Node for splitting/filtering IDS files.

    Accepts an IDS file and a list of filter strings, returns a valid
    IDS XML containing only the matched specifications and requirements.

    Filter strings are matched in two phases:
      Phase 1 (spec selection): strings matching spec.name or entity type
      Phase 2 (requirement filtering): remaining strings matched against
              propertySet, baseName, attribute name, material value
    """

    def inspect(self, ids_path: str) -> List[Dict[str, Any]]:
        """Return structured summary of all specs and facets in an IDS file."""
        my_ids = ids.open(ids_path)
        result = []
        for si, spec in enumerate(my_ids.specifications):
            applicability_info = []
            for fi, facet in enumerate(spec.applicability):
                applicability_info.append(self._describe_facet(fi, facet))

            requirements_info = []
            for fi, facet in enumerate(spec.requirements):
                requirements_info.append(self._describe_facet(fi, facet))

            result.append({
                "spec_index": si,
                "spec_name": spec.name,
                "entity": self._get_entity_names(spec),
                "applicability": applicability_info,
                "requirements": requirements_info,
            })
        return result

    def split(self, ids_path: str, filters: str) -> str:
        """
        Filter an IDS file and return valid IDS XML string.

        Args:
            ids_path: Path to source IDS file.
            filters: Comma-separated filter string (entity types, spec names,
                     property set names, property names, material values, etc.)

        Returns:
            Valid IDS XML string with only matched specs/requirements.

        Raises:
            ValueError: If no specifications match the filters.
        """
        source = ids.open(ids_path)
        filter_list = [f.strip() for f in filters.split(",") if f.strip()]
        filters_lower = [f.lower() for f in filter_list]

        spec_selectors: Set[int] = set()
        used_filter_indices: Set[int] = set()

        for fi, fstr in enumerate(filters_lower):
            for si, spec in enumerate(source.specifications):
                if self._matches_spec(spec, fstr):
                    spec_selectors.add(si)
                    used_filter_indices.add(fi)

        facet_filters = [
            filters_lower[i] for i in range(len(filters_lower))
            if i not in used_filter_indices
        ]

        if not spec_selectors:
            raise ValueError(
                f"No specifications match filters: {filter_list}. "
                f"Available specs: {[s.name for s in source.specifications]}"
            )

        new_ids = ids.Ids()
        new_ids.info = source.info.copy()

        for si in sorted(spec_selectors):
            spec = copy.deepcopy(source.specifications[si])

            if facet_filters:
                filtered_reqs = [
                    req for req in spec.requirements
                    if self._requirement_matches_any(req, facet_filters)
                ]
                spec.requirements = filtered_reqs

            new_ids.specifications.append(spec)

        return new_ids.to_string()

    def save(self, xml_string: str, output_path: str) -> None:
        """Write IDS XML string to file."""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(xml_string)

    # ── Spec matching ──

    @staticmethod
    def _matches_spec(spec, filter_str: str) -> bool:
        """Check if a filter string selects this specification (by name or entity)."""
        if spec.name and spec.name.lower() == filter_str:
            return True
        for facet in spec.applicability:
            if type(facet).__name__ == "Entity":
                entity_names = IDSSplitNode._extract_entity_names(facet)
                if any(n.lower() == filter_str for n in entity_names):
                    return True
        return False

    # ── Requirement matching ──

    @staticmethod
    def _requirement_matches_any(req, facet_filters: List[str]) -> bool:
        """Check if a requirement facet matches any of the facet filter strings."""
        ft = type(req).__name__
        searchable_values: List[str] = []

        if ft == "Property":
            if req.propertySet:
                searchable_values.append(str(req.propertySet))
            if req.baseName:
                searchable_values.append(str(req.baseName))
        elif ft == "Attribute":
            if req.name:
                searchable_values.append(str(req.name))
        elif ft == "Material":
            searchable_values.append("material")
            val = getattr(req, "value", None)
            if val is not None:
                searchable_values.append(str(val))
        elif ft == "Classification":
            searchable_values.append("classification")
            for attr in ["system", "value"]:
                val = getattr(req, attr, None)
                if val is not None:
                    searchable_values.append(str(val))
        elif ft == "PartOf":
            searchable_values.append("partof")
            for attr in ["relation", "name"]:
                val = getattr(req, attr, None)
                if val is not None:
                    searchable_values.append(str(val))

        searchable_lower = [v.lower() for v in searchable_values]
        return any(ff in searchable_lower for ff in facet_filters)

    # ── Entity name helpers ──

    @staticmethod
    def _extract_entity_names(facet) -> List[str]:
        """Extract all entity names from an Entity facet (handles Restriction enums)."""
        name = facet.name
        if isinstance(name, Restriction):
            vals = name.options.get("enumeration", [])
            if vals:
                return [v.upper() for v in vals]
        elif isinstance(name, dict):
            vals = name.get("enumeration", [])
            if vals:
                return [v.upper() for v in vals]
        if name:
            return [str(name).upper()]
        return []

    @staticmethod
    def _get_entity_names(spec) -> str:
        """Get display string for entity names in a spec's applicability."""
        for facet in spec.applicability:
            if type(facet).__name__ == "Entity":
                names = IDSSplitNode._extract_entity_names(facet)
                return "/".join(names) if names else "UNKNOWN"
        return "UNKNOWN"

    # ── Facet description ──

    @staticmethod
    def _describe_facet(index: int, facet) -> Dict[str, Any]:
        """Create a human-readable description of a facet."""
        ft = type(facet).__name__
        info: Dict[str, Any] = {"index": index, "type": ft.lower()}

        if ft == "Entity":
            names = IDSSplitNode._extract_entity_names(facet)
            info["name"] = "/".join(names)
            pdt = getattr(facet, "predefinedType", None)
            if pdt:
                info["predefinedType"] = str(pdt)
        elif ft == "Attribute":
            info["name"] = str(facet.name) if facet.name else None
            val = getattr(facet, "value", None)
            if val is not None:
                info["value"] = str(val)
        elif ft == "Property":
            info["pset"] = str(facet.propertySet) if facet.propertySet else None
            info["name"] = str(facet.baseName) if facet.baseName else None
            val = getattr(facet, "value", None)
            if isinstance(val, Restriction):
                info["constraint"] = ",".join(f"{k}={v}" for k, v in val.options.items())
            elif val is not None:
                info["value"] = str(val)
        elif ft == "Material":
            val = getattr(facet, "value", None)
            if val is not None:
                info["value"] = str(val)
        elif ft == "Classification":
            for attr in ["system", "value"]:
                val = getattr(facet, attr, None)
                if val is not None:
                    info[attr] = str(val)
        elif ft == "PartOf":
            for attr in ["relation", "name"]:
                val = getattr(facet, attr, None)
                if val is not None:
                    info[attr] = str(val)

        return info


# ═══════════════════════════════════════════════════════════════
# TESTS
# ═══════════════════════════════════════════════════════════════

def run_tests():
    INFRA_IDS = f"{FIXTURES}/pcert-infra-010/Exercise010_Infra.ids"
    BUILDING_IDS = f"{FIXTURES}/pcert-building-010/Exercise010_Building.ids"

    node = IDSSplitNode()
    results = {"total": 0, "passed": 0, "failed": 0}

    def record(name: str, ok: bool, detail: str = ""):
        results["total"] += 1
        if ok:
            results["passed"] += 1
        else:
            results["failed"] += 1
        status = "PASS" if ok else "FAIL"
        print(f"  {status}: {name}" + (f" — {detail}" if detail else ""))

    # ── inspect ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: IDSSplitNode.inspect()                ║")
    print("╚══════════════════════════════════════════════╝")

    infra_summary = node.inspect(INFRA_IDS)
    record("inspect-infra-count", len(infra_summary) == 2, f"specs={len(infra_summary)}")
    record("inspect-infra-names",
           infra_summary[0]["spec_name"] == "Beams" and infra_summary[1]["spec_name"] == "Columns",
           f"names={[s['spec_name'] for s in infra_summary]}")
    record("inspect-infra-entity",
           infra_summary[0]["entity"] == "IFCBEAM",
           f"entity={infra_summary[0]['entity']}")
    record("inspect-infra-reqs",
           len(infra_summary[0]["requirements"]) == 3,
           f"Beams requirements={len(infra_summary[0]['requirements'])}")

    building_summary = node.inspect(BUILDING_IDS)
    record("inspect-building-entity-enum",
           building_summary[0]["entity"] == "IFCWALL/IFCWALLSTANDARDCASE",
           f"entity={building_summary[0]['entity']}")

    # ── split: single spec by name ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — single spec by name           ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(INFRA_IDS, "Columns")
    parsed = ids.open(xml)
    record("split-by-name-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-by-name-name", parsed.specifications[0].name == "Columns",
           f"name={parsed.specifications[0].name}")
    record("split-by-name-reqs", len(parsed.specifications[0].requirements) == 3,
           f"requirements={len(parsed.specifications[0].requirements)}")

    # ── split: spec by entity type ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — spec by entity type            ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(BUILDING_IDS, "IfcWall")
    parsed = ids.open(xml)
    record("split-by-entity-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-by-entity-name", parsed.specifications[0].name == "Walls",
           f"name={parsed.specifications[0].name}")
    record("split-by-entity-all-reqs", len(parsed.specifications[0].requirements) == 3,
           f"requirements={len(parsed.specifications[0].requirements)}")

    # ── split: entity + pset filter ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — entity + pset filter           ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(BUILDING_IDS, "IfcWall, Pset_WallCommon")
    parsed = ids.open(xml)
    record("split-entity-pset-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-entity-pset-reqs", len(parsed.specifications[0].requirements) == 3,
           f"requirements={len(parsed.specifications[0].requirements)} (all match Pset_WallCommon)")

    # ── split: entity + property name filter ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — entity + property name filter  ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(BUILDING_IDS, "IfcWall, LoadBearing")
    parsed = ids.open(xml)
    record("split-entity-prop-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-entity-prop-reqs", len(parsed.specifications[0].requirements) == 1,
           f"requirements={len(parsed.specifications[0].requirements)}")
    if parsed.specifications[0].requirements:
        req = parsed.specifications[0].requirements[0]
        record("split-entity-prop-correct",
               type(req).__name__ == "Property" and req.baseName == "LoadBearing",
               f"type={type(req).__name__}, baseName={req.baseName}")

    # ── split: multi-spec ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — multiple specs                 ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(INFRA_IDS, "Beams, Columns")
    parsed = ids.open(xml)
    record("split-multi-count", len(parsed.specifications) == 2,
           f"specs={len(parsed.specifications)}")
    spec_names = [s.name for s in parsed.specifications]
    record("split-multi-names", "Beams" in spec_names and "Columns" in spec_names,
           f"names={spec_names}")

    # ── split: material filter ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — material filter                ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(INFRA_IDS, "Beams, material")
    parsed = ids.open(xml)
    record("split-material-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-material-reqs", len(parsed.specifications[0].requirements) == 1,
           f"requirements={len(parsed.specifications[0].requirements)}")
    if parsed.specifications[0].requirements:
        req = parsed.specifications[0].requirements[0]
        record("split-material-type", type(req).__name__ == "Material",
               f"type={type(req).__name__}")

    # ── split: round-trip validity ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — round-trip validity            ║")
    print("╚══════════════════════════════════════════════╝")

    for test_name, ids_path, filters in [
        ("infra-columns", INFRA_IDS, "Columns"),
        ("building-walls-lb", BUILDING_IDS, "IfcWall, LoadBearing"),
        ("building-beams", BUILDING_IDS, "IfcBeam"),
        ("infra-all", INFRA_IDS, "Beams, Columns"),
    ]:
        xml = node.split(ids_path, filters)
        try:
            reparsed = ids.open(xml)
            has_specs = len(reparsed.specifications) > 0
            all_have_applicability = all(
                len(s.applicability) > 0 for s in reparsed.specifications
            )
            record(f"roundtrip-{test_name}",
                   has_specs and all_have_applicability,
                   f"specs={len(reparsed.specifications)}, valid=True")
        except Exception as e:
            record(f"roundtrip-{test_name}", False, f"parse failed: {e}")

    # ── split: error on no match ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — error on no match              ║")
    print("╚══════════════════════════════════════════════╝")

    try:
        node.split(INFRA_IDS, "IfcDoor")
        record("split-no-match-error", False, "should have raised ValueError")
    except ValueError as e:
        record("split-no-match-error", True, f"ValueError: {e}")

    # ── Summary ──
    print(f"\n{'=' * 60}")
    print(f"RESULTS: {results['passed']}/{results['total']} passed, "
          f"{results['failed']} failed")
    print(f"{'=' * 60}")

    return results["failed"] == 0


if __name__ == "__main__":
    ok = run_tests()
    sys.exit(0 if ok else 1)
