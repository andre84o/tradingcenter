"use server";

import { redirect } from "next/navigation";

import { createClient } from "@/lib/supabase/server";

type BackendSession = {
  access_token: string;
  refresh_token: string;
};

export async function login(formData: FormData) {
  const identifier = String(formData.get("identifier") ?? "").trim();
  const password = String(formData.get("password") ?? "");

  if (!identifier || !password) {
    redirect(
      "/?error=Email%20or%20username%20and%20password%20are%20required",
    );
  }

  const supabase = await createClient();

  if (identifier.includes("@")) {
    const { error } = await supabase.auth.signInWithPassword({
      email: identifier,
      password,
    });

    if (error) {
      redirect("/?error=Invalid%20email%2C%20username%20or%20password");
    }

    redirect("/dashboard");
  }

  const apiUrl = process.env.TRADING_API_URL?.replace(/\/$/, "");

  if (!apiUrl) {
    redirect("/?error=Username%20login%20is%20temporarily%20unavailable");
  }

  let response: Response;

  try {
    response = await fetch(`${apiUrl}/v1/auth/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        identifier,
        password,
      }),
      cache: "no-store",
    });
  } catch {
    redirect("/?error=Username%20login%20is%20temporarily%20unavailable");
  }

  if (!response.ok) {
    redirect("/?error=Invalid%20email%2C%20username%20or%20password");
  }

  const session = (await response.json()) as BackendSession;

  const { error } = await supabase.auth.setSession({
    access_token: session.access_token,
    refresh_token: session.refresh_token,
  });

  if (error) {
    redirect("/?error=Invalid%20email%2C%20username%20or%20password");
  }

  redirect("/dashboard");
}

export async function logout() {
  const supabase = await createClient();
  await supabase.auth.signOut();
  redirect("/");
}
