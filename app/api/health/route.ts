export async function GET() {
  return Response.json({
    service: "tradingcenter-web",
    status: "ok",
  });
}
