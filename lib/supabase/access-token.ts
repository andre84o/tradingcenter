import type { SupabaseClient } from "@supabase/supabase-js";


export async function requireAccessToken(
  supabase: SupabaseClient,
  errorMessage = "Authentication session is missing",
): Promise<string> {
  const {
    data: { session },
  } = await supabase.auth.getSession();
  if (!session?.access_token) {
    throw new Error(errorMessage);
  }
  return session.access_token;
}
