---
name: lockdoc
description: Check third-party APIs against the versions installed in this project before writing code that uses them. Use when calling a library function, class or method you haven't verified in this session, especially pydantic, SQLAlchemy, OpenAI/Anthropic SDKs, LangChain, NumPy, zod, Next.js or any package with recent major versions.
---

The lockdoc MCP tools answer from the packages installed in this project, not from memory.

- Before using a third-party API, call `lookup_symbol` with its full path: `pydantic.BaseModel.model_validate`, `sqlalchemy.orm.Session.execute`, or for TypeScript `zod:z.string`, `next/server:NextResponse`.
- If it says `not found`, use one of the suggested names. Don't fall back to the name you remembered.
- If it says `DEPRECATED`, use the replacement it gives.
- Use `search_api` when you know what you want but not the name ("retry", "stream", "validate json").
- When the project pins a different major version than you expect, call `api_diff` to see what moved.
- `project_overview` lists the direct dependencies and any lockfile/environment mismatch.
