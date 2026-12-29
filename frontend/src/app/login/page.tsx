import { redirect } from "next/navigation";
import { LoginForm } from "@/components/LoginForm";
import { getServerSessionStatus } from "@/lib/api-server";

export const dynamic = "force-dynamic";

export default async function LoginPage() {
  const session = await getServerSessionStatus();
  if (session.authenticated) {
    redirect("/");
  }

  return (
    <LoginForm
      configured={session.configured}
      required={session.required}
    />
  );
}
