import { NextRequest, NextResponse } from 'next/server';
import { backendFetch } from '@/lib/backend';
import { getSessionToken } from '@/lib/session';

export async function GET() {
  const token = await getSessionToken();
  if (!token) return NextResponse.json({ error: 'Not signed in.' }, { status: 401 });
  const result = await backendFetch('/legal/acceptance', { token });
  return NextResponse.json(result.data, { status: result.ok ? 200 : result.status || 502 });
}

export async function POST(req: NextRequest) {
  const token = await getSessionToken();
  if (!token) return NextResponse.json({ error: 'Not signed in.' }, { status: 401 });
  const body = (await req.json().catch(() => ({}))) as { version?: string };
  const result = await backendFetch('/legal/acceptance', { method: 'POST', body: { version: body.version }, token });
  return NextResponse.json(result.data, { status: result.ok ? 200 : result.status || 502 });
}
