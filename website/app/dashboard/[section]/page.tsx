import { notFound, redirect } from "next/navigation";
import { createClient } from "@/lib/supabase/server";
import SectionWorkspace from "../section-workspace";
import IntegrationManager from "../integration-manager";
import FeedsManager from "../feeds-manager";
import AdvertisingManager from "../advertising-manager";
import AgentsManager from "../agents-manager";

const supportedSections = new Set([
  "api-connections", "rss-feed",
  "ai-configuration", "audio-settings", "ad-slots",
  "advertising", "publishing-schedule", "episodes", "subscription", "settings",
  "agents",
]);

export default async function DashboardSectionPage({ params }: { params: Promise<{ section: string }> }) {
  const { section } = await params;
  if (section === "sports-news-feeds") redirect("/dashboard/rss-feed");
  if (section === "advertising") redirect("/dashboard/ad-slots");
  if (!supportedSections.has(section)) notFound();

  const supabase = await createClient();
  const { data: { user }, error } = await supabase.auth.getUser();
  if (error || !user) redirect("/login");

  if (section === "agents") {
    const { data: workspace, error: workspaceError } = await supabase
      .from("workspaces")
      .select("plan")
      .eq("owner_id", user.id)
      .maybeSingle();

    // Agents are reserved for protected Admin and permanent Lifetime plans.
    // The API and database apply the same gate independently.
    if (workspaceError || !workspace || !["admin", "lifetime"].includes(workspace.plan)) notFound();

    return <AgentsManager />;
  }

  if (section === "api-connections") {
    return <section className="dash-main">
      <div className="dash-top"><div><p className="section-kicker">INTEGRATIONS</p><h1>API Connections</h1><p>Save your Spreaker, Groq and Gemini credentials to your private account.</p></div><span className="pill">Encrypted vault</span></div>
      <IntegrationManager />
    </section>;
  }
  if (section === "rss-feed") return <FeedsManager />;
  if (section === "ad-slots") return <AdvertisingManager />;

  return <SectionWorkspace section={section as "ai-configuration" | "audio-settings" | "publishing-schedule" | "episodes" | "subscription" | "settings"} />;
}
