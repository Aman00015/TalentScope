import { Hono } from "hono"

const app = new Hono()

app.all("/api/runs/*", async (context) => {
  const base = process.env.TALENTSCOPE_API_URL
  if (!base) {
    return context.json({ detail: "The TalentScope API is unavailable." }, 503)
  }

  const request = context.req.raw
  const { pathname, search } = new URL(request.url)
  const target = new URL(base)
  target.pathname = pathname.replace(/\/$/, "")
  target.search = search
  const headers = new Headers()
  const contentType = request.headers.get("content-type")
  if (contentType) headers.set("content-type", contentType)

  let upstream
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body: request.body,
      duplex: "half",
      redirect: "error",
    })
  } catch {
    return context.json({ detail: "Could not reach the TalentScope API." }, 502)
  }

  const responseHeaders = new Headers({ "cache-control": "no-store" })
  for (const name of ["content-type", "content-disposition", "allow"]) {
    const value = upstream.headers.get(name)
    if (value) responseHeaders.set(name, value)
  }

  return new Response(upstream.body, { status: upstream.status, headers: responseHeaders })
})

export default app
