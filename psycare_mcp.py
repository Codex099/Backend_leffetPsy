#!/usr/bin/env python3
"""PsyCare MCP Bridge - Claude Desktop"""
import json, os, sys, asyncio
import requests
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

API_URL = os.environ.get("PSYCARE_API_URL", "https://leffetpsy.vercel.app").rstrip("/")
MCP_TOKEN = os.environ.get("PSYCARE_MCP_TOKEN", "")

if not MCP_TOKEN:
    print("WARNING: PSYCARE_MCP_TOKEN non defini.", file=sys.stderr)

def _h(): return {"Authorization": f"Bearer {MCP_TOKEN}", "Content-Type": "application/json"}
def _ok(r):
    if r.status_code == 401: return {"erreur": "Token MCP invalide ou revoque."}
    if r.status_code == 403: return {"erreur": "Acces refuse."}
    if r.status_code == 404: return {"erreur": "Ressource introuvable."}
    r.raise_for_status(); return r.json()
def _get(path, params=None):
    try: return _ok(requests.get(f"{API_URL}{path}", headers=_h(), params=params, timeout=15))
    except Exception as e: return {"erreur": str(e)}
def _post(path, body):
    try: return _ok(requests.post(f"{API_URL}{path}", headers=_h(), json=body, timeout=15))
    except Exception as e: return {"erreur": str(e)}
def _patch(path, body):
    try: return _ok(requests.patch(f"{API_URL}{path}", headers=_h(), json=body, timeout=15))
    except Exception as e: return {"erreur": str(e)}

TOOLS = [
    Tool(name="rechercher_patient", description="US2 Recherche patients par nom ou prenom dans PsyCare.", inputSchema={"type":"object","properties":{"q":{"type":"string","description":"Nom ou prenom (min 2 car)"}},"required":["q"]}),
    Tool(name="dossier_medical", description="US2 Fiche complete et dossier medical d un patient.", inputSchema={"type":"object","properties":{"patient_id":{"type":"string"}},"required":["patient_id"]}),
    Tool(name="historique_seances", description="US3 Historique seances d un patient (date, duree, notes).", inputSchema={"type":"object","properties":{"patient_id":{"type":"string"},"limit":{"type":"integer","default":20,"minimum":1,"maximum":100}},"required":["patient_id"]}),
    Tool(name="lister_plans", description="US4 Plans therapeutiques et etapes d un patient.", inputSchema={"type":"object","properties":{"patient_id":{"type":"string"},"statut":{"type":"string","enum":["actif","archive","suspendu"]}},"required":["patient_id"]}),
    Tool(name="creer_plan", description="US5 Cree un plan therapeutique complet avec etapes.", inputSchema={"type":"object","properties":{"patient_id":{"type":"string"},"titre":{"type":"string"},"etapes":{"type":"array","items":{"type":"object","properties":{"titre":{"type":"string"},"description":{"type":"string"},"ordre":{"type":"integer"}},"required":["titre"]}},"date_debut":{"type":"string"},"date_fin":{"type":"string"}},"required":["patient_id","titre","etapes"]}),
    Tool(name="modifier_plan", description="US6 Modifie un plan therapeutique (titre, statut, dates).", inputSchema={"type":"object","properties":{"plan_id":{"type":"string"},"titre":{"type":"string"},"statut":{"type":"string","enum":["actif","archive","suspendu"]},"date_debut":{"type":"string"},"date_fin":{"type":"string"}},"required":["plan_id"]}),
    Tool(name="modifier_etape", description="US6 Modifie une etape d un plan (titre, statut, ordre).", inputSchema={"type":"object","properties":{"plan_id":{"type":"string"},"etape_id":{"type":"string"},"titre":{"type":"string"},"description":{"type":"string"},"statut":{"type":"string","enum":["a_faire","en_cours","fait"]},"ordre":{"type":"integer"}},"required":["plan_id","etape_id"]}),
]

def _run(name, a):
    if name == "rechercher_patient": return _get("/api/mcp/patients/search", {"q": a["q"]})
    if name == "dossier_medical": return _get(f"/api/mcp/patients/{a['patient_id']}/dossier")
    if name == "historique_seances": return _get(f"/api/mcp/patients/{a['patient_id']}/seances", {"limit": a.get("limit", 20)})
    if name == "lister_plans":
        p = {}
        if "statut" in a: p["statut"] = a["statut"]
        return _get(f"/api/mcp/patients/{a['patient_id']}/plans", p)
    if name == "creer_plan":
        etapes = [
            {**e, "ordre": e.get("ordre", idx + 1)}
            for idx, e in enumerate(a["etapes"])
        ]
        b = {"titre": a["titre"], "etapes": etapes}
        if "date_debut" in a: b["date_debut"] = a["date_debut"]
        if "date_fin" in a: b["date_fin"] = a["date_fin"]
        elif "date_fin_prevue" in a: b["date_fin"] = a["date_fin_prevue"]
        return _post(f"/api/mcp/patients/{a['patient_id']}/plans", b)
    if name == "modifier_plan":
        body = {k: v for k, v in a.items() if k != "plan_id"}
        if "date_fin_prevue" in body and "date_fin" not in body:
            body["date_fin"] = body.pop("date_fin_prevue")
        return _patch(f"/api/mcp/plans/{a['plan_id']}", body)
    if name == "modifier_etape":
        return _patch(f"/api/mcp/plans/{a['plan_id']}/etapes/{a['etape_id']}", {k: v for k, v in a.items() if k not in ("plan_id","etape_id")})
    return {"erreur": f"Outil inconnu: {name}"}

async def main():
    server = Server("psycare")
    @server.list_tools()
    async def lt(): return TOOLS
    @server.call_tool()
    async def ct(name, arguments):
        return [TextContent(type="text", text=json.dumps(_run(name, arguments), ensure_ascii=False, indent=2))]
    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())

if __name__ == "__main__":
    asyncio.run(main())
