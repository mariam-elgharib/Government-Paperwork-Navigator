"""End-to-end tests for the Model Context Protocol (MCP) server (C4)."""

from __future__ import annotations

import asyncio
import json

from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.mcp_server import create_mcp_server


def test_mcp_server_exposes_all_10_tools_resources_and_prompts(pg_db: DatabaseManager) -> None:
    mcp = create_mcp_server(db=pg_db)

    async def _exercise() -> None:
        tools = await mcp.list_tools()
        tool_names = sorted(t.name for t in tools)
        assert len(tool_names) == 10
        assert "official_document_search" in tool_names
        assert "procedural_dependency_planner" in tool_names
        assert "simulated_government_portal" in tool_names

        # Call official_document_search through MCP protocol
        search_res = await mcp.call_tool(
            "official_document_search",
            {"query": "Law 6 of 2025 simplified tax regime", "top_k": 3},
        )
        raw_text = search_res[0].text if isinstance(search_res, list) else str(search_res)
        if hasattr(search_res, "content"):
            raw_text = search_res.content[0].text
        parsed = json.loads(raw_text)
        assert parsed["ok"] is True
        assert parsed["data"]["results"][0]["doc_id"] == "eta_law_6_2025_simplified_tax_v1"

        # Verify HITL approval gate is enforced over MCP as well
        portal_res = await mcp.call_tool(
            "simulated_government_portal",
            {
                "user_id": "mcp_user_1",
                "case_id": "case_mcp_1",
                "authority": "ETA",
                "procedure_code": "eta_tax_card",
                "human_approved": False,
            },
        )
        portal_txt = portal_res[0].text if isinstance(portal_res, list) else str(portal_res)
        if hasattr(portal_res, "content"):
            portal_txt = portal_res.content[0].text
        portal_parsed = json.loads(portal_txt)
        assert portal_parsed["ok"] is False
        assert portal_parsed["error"]["code"] == "DOMAIN_ERROR"

        # Verify MCP Resources (18 official Egyptian KB docs)
        resources = await mcp.list_resources()
        uris = [str(r.uri) for r in resources]
        assert "egypt://knowledge-base/catalog" in uris

        catalog_contents = await mcp.read_resource("egypt://knowledge-base/catalog")
        cat_txt = (
            catalog_contents[0].content
            if hasattr(catalog_contents[0], "content")
            else str(catalog_contents[0])
        )
        cat_data = json.loads(cat_txt)
        assert cat_data["count"] == 18

        doc_contents = await mcp.read_resource("egypt://knowledge-base/doc/gafi_llc_v2")
        doc_txt = (
            doc_contents[0].content
            if hasattr(doc_contents[0], "content")
            else str(doc_contents[0])
        )
        doc_data = json.loads(doc_txt)
        assert doc_data["doc_id"] == "gafi_llc_v2"

        # Verify MCP Prompts
        prompts = await mcp.list_prompts()
        prompt_names = {p.name for p in prompts}
        assert {"egypt_business_roadmap", "verify_egyptian_document"} <= prompt_names

        prompt_msg = await mcp.get_prompt(
            "egypt_business_roadmap",
            {"business_description": "small cafe in Giza", "governorate": "Giza"},
        )
        assert "Giza" in str(prompt_msg)

    asyncio.run(_exercise())
