import { NextRequest, NextResponse } from 'next/server';
import { hashSecret, sealHandoff } from '@/lib/desktop-handoff';
import { getSessionToken } from '@/lib/session';

const SECRET_PATTERN = /^[A-Za-z0-9_-]{32,128}$/;
const SESSION_DAYS = 7;

/**
 * After an email sign-in or sign-up in the browser that Xelora Desktop opened,
 * seal the new session into a one-time code for xelora://auth. Same protection
 * as the Google flow: the code only works with the desktop's own secret.
 */
export async function POST(req: NextRequest) {
  const body = (await req.json().catch(() => ({}))) as { secret?: string; isNewUser?: boolean };
  const token = await getSessionToken();
  if (!token) return NextResponse.json({ error: 'Not signed in.' }, { status: 401 });
  if (!body.secret || !SECRET_PATTERN.test(body.secret)) {
    return NextResponse.json({ error: 'Invalid desktop link.' }, { status: 400 });
  }
  const code = sealHandoff({
    token,
    expiresAt: new Date(Date.now() + SESSION_DAYS * 86_400_000).toISOString(),
    isNewUser: body.isNewUser === true,
    secretHash: hashSecret(body.secret),
  });
  if (!code) return NextResponse.json({ error: 'Desktop sign-in is not configured.' }, { status: 503 });
  return NextResponse.json({ code });
}
