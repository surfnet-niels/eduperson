#! /bin/python3

import sys
import json
import re
from pathlib import Path


def loadJSON(json_file):
    with open(json_file) as json_file:
        return json.load(json_file)

def p(message, writetolog=False):
    if writetolog:
        write_log(message)
    else:
        print(message)

def pj(the_json, writetolog=False):
    p(json.dumps(the_json, indent=4, sort_keys=False), writetolog)

def write_file(contents, filepath, mkpath=True, overwrite=False, type='txt'):
    if mkpath:
        Path(filepath).mkdir(parents=True, exist_ok=overwrite)

    if overwrite:
        f = open(filepath, "w", encoding="utf-8")
    else:
        f = open(filepath, "a", encoding="utf-8")

    match type:
        case 'yaml':
            # optional: only used if you ever pass type='yaml'
            import yaml  # lazy import to avoid dependency unless needed
            yaml.preserve_quotes = True
            yaml.dump(contents, f, allow_unicode=True)
        case 'json':
            f.write(json.dumps(
                contents,
                sort_keys=False,
                indent=4,
                ensure_ascii=False,
                separators=(',', ':')
            ))
        case _:
            # assume text
            f.write(contents + "\n")

    f.close()

def replace_capitals(s):
    return ''.join([("" + ("_" + char.lower()) if char.isupper() else char) for char in s]).strip()

def fixName(name):
    # keep common abbreviations nice after snake-case
    return (name
            .replace("_i_d", "_id")
            .replace("_d_n", "_dn")
            .replace("_u_r_i", "_uri")
            .replace("_s_m_i_m_e", "_smime"))

def convert_schemaname(attributeName):
    # Map SCIM/LDAP attribute names to claim names
    s = attributeName
    if s.startswith('eduPerson'):
        return ("eduperson" + fixName(replace_capitals(s[9:])))
    elif s.startswith('voPerson'):
        return ("voperson" + fixName(replace_capitals(s[7:])))
    elif s.startswith('Schac'):
        return ("schac" + fixName(replace_capitals(s[5:])))
    else:
        return fixName(replace_capitals(s))

def human_label_from_attr(attr_name: str) -> str:
    """
    Turn e.g. 'eduPersonPrincipalNamePrior' -> 'eduPerson Principal Name Prior'
    with a few acronym touch-ups.
    """
    # insert spaces before capitals (except at start)
    label = re.sub(r'(?<!^)(?=[A-Z])', ' ', attr_name).strip()
    # tidy acronyms/specials
    label = (label
             .replace(" Dn", " DN")
             .replace(" Id", " ID")
             .replace(" Uri", " URI")
             .replace(" Orcid", " ORCID")
             .replace(" Smime", " S/MIME"))
    return label

def build_object_props(scim_attributes):
    """
    Build the JSON Schema 'properties' payload (your current logic),
    with the same special cases you already had.
    """
    object_props = {}
    for att in scim_attributes:
        name_raw = att['name']
        name = convert_schemaname(name_raw)
        object_props[name] = {
            "type": att.get('type', 'string'),
            "description": att.get('description', '')
        }

        # enums
        if 'canonicalValues' in att:
            object_props[name]['enum'] = att['canonicalValues']

        # special cases
        match name_raw:
            case "mail":
                object_props[name]['format'] = "email"
            case "eduPersonEntitlement":
                object_props[name]['format'] = "uri"
            case "eduPersonPrincipalName" | "eduPersonPrincipalNamePrior" | "eduPersonScopedAffiliation":
                object_props[name]['pattern'] = "^\\S+@\\S+\\.\\S+$"
            case "eduPersonTargetedID":
                object_props[name]['description'] = 'A persistent, non-reassigned, opaque identifier for a principal.'
                object_props[name]['deprecated'] = True
            case "eduPersonAssurance" | "labeledURI":
                object_props[name]['type'] = "array"
                object_props[name]['anyof'] = {"type": "uri"}
            case "homePhone" | "facsimileTelephoneNumber" | "mobile" | "pager" | "telephoneNumber":
                object_props[name]['type'] = "array"
                object_props[name]['anyof'] = {
                    "type": ["string", "null"],
                    "minLength": 10,
                    "maxLength": 20,
                    "pattern": "^(\\([0-9]{3}\\))?[0-9]{3}-[0-9]{4}$"
                }
    return object_props

def build_sdjwt_claims(scim_attributes):
    """
    Create the 'claims' array for the SD-JWT presentation profile.
    Each item includes:
      - path: [<snake_case_claim_name>]
      - display: [{lang,label,description}]
      - sd: "allowed"
    """
    claims = []
    for att in scim_attributes:
        attr_name = att['name']
        path = [convert_schemaname(attr_name)]
        label = human_label_from_attr(attr_name)
        description = att.get('description', '')
        claims.append({
            "path": path,
            "display": [{
                "lang": "en-US",
                "label": label,
                "description": description
            }],
            "sd": "allowed"
        })
    return claims

def main(argv):
    schemaFile = {
        "vcdm2.0": "eduPerson_202208_v4_4_0_vcdm.json",
        "sdjwt": "eduPerson_202208_v4_4_0_sdjwt.json"
    }

    # Load the SCIM-flavored source schema
    # (from https://github.com/REFEDS/eduperson/pull/25 in your note)
    scimSchema = loadJSON('eduperson_schema.json')
    scim_attributes = scimSchema['attributes']

    # Build shared JSON Schema properties (used by both outputs)
    object_props = build_object_props(scim_attributes)

    for out_type, filename in schemaFile.items():
        # Common schema header (used inside the sdjwt.schema block and for vcdm)
        base_schema = {
            "$id": "https://refeds.org/schemas/vc/" + filename,
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$comment": ("This schema implements the eduPerson schema version 4.4.0 (2022-08) - "
                         "https://wiki.refeds.org/display/STAN/eduPerson+%28202208%29+v4.4.0. "
                         "This schema is maintained by REFEDs (https://refeds.org). The mission of REFEDS "
                         "(the Research and Education FEDerations group) is to be the voice that articulates "
                         "the mutual needs of research and education identity federations worldwide."),
            "title": "eduPersonCredential",
            "description": "Schema for verifiable credential claims describing a user in the context of eduPerson",
            "type": "object",
        }

        match out_type:
            case "vcdm2.0":
                # keep existing structure
                schema = dict(base_schema)
                schema["properties"] = {
                    "credentialSubject": {
                        "type": "object",
                        "properties": object_props
                    }
                }
                write_file(schema, filename, mkpath=False, overwrite=True, type='json')

            case "sdjwt":
                # New SD-JWT container format (as per your example)
                claims = build_sdjwt_claims(scim_attributes)

                # Embed the JSON Schema under "schema", with top-level properties (not credentialSubject)
                schema_for_sdjwt = dict(base_schema)
                schema_for_sdjwt["properties"] = object_props

                sdjwt_doc = {
                    "vct": "urn:surf:edu-person:14.4.0",
                    "name": "eduPersonCredential",
                    "description": "Schema for verifiable credential claims describing a user in the context of eduPerson",
                    "display": [{
                        "lang": "en-US",
                        "name": "eduPerson Credential",
                        "description": "Claims describing a user in the eduPerson context"
                    }],
                    "claims": claims,
                    "schema": schema_for_sdjwt
                }

                write_file(sdjwt_doc, filename, mkpath=False, overwrite=True, type='json')

if __name__ == "__main__":
    main(sys.argv[1:])
