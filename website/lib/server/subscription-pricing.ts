import type { SupabaseClient } from "@supabase/supabase-js";

export type SubscriptionInterval = "monthly" | "yearly";

export type SubscriptionWorkspaceState = {
  plan: string;
  subscription_started_at: string | null;
};

export type SubscriptionCheckoutTerms = {
  amountKsh: number;
  durationMonths: 1 | 2 | 12;
  description: string;
};

export const MONTHLY_RENEWAL_PRICE_KSH = 3000;
export const MONTHLY_INTRO_PRICE_KSH = 4500;
export const YEARLY_PRICE_KSH = 25000;

/**
 * New-customer eligibility is derived only from server-side workspace and
 * payment history. A previous paid subscription or a redeemed paid promo
 * disqualifies the account from the introductory offer.
 */
export async function canUseMonthlyIntroOffer(
  admin: SupabaseClient,
  ownerId: string,
  workspace: SubscriptionWorkspaceState,
): Promise<boolean> {
  if (workspace.plan !== "free" || workspace.subscription_started_at) {
    return false;
  }

  const [paidPayment, promoRedemption] = await Promise.all([
    admin
      .from("billing_payments")
      .select("id")
      .eq("owner_id", ownerId)
      .eq("status", "paid")
      .limit(1)
      .maybeSingle(),
    admin
      .from("promo_code_redemptions")
      .select("id")
      .eq("owner_id", ownerId)
      .limit(1)
      .maybeSingle(),
  ]);

  if (paidPayment.error || promoRedemption.error) {
    throw new Error("Could not verify new-customer offer eligibility.");
  }

  return !paidPayment.data && !promoRedemption.data;
}

export function getSubscriptionCheckoutTerms(
  interval: SubscriptionInterval,
  useMonthlyIntroOffer: boolean,
): SubscriptionCheckoutTerms {
  if (interval === "yearly") {
    return {
      amountKsh: YEARLY_PRICE_KSH,
      durationMonths: 12,
      description: "Podcasti yearly subscription (12 months)",
    };
  }

  if (useMonthlyIntroOffer) {
    return {
      amountKsh: MONTHLY_INTRO_PRICE_KSH,
      durationMonths: 2,
      description: "Podcasti new-customer offer (2 months)",
    };
  }

  return {
    amountKsh: MONTHLY_RENEWAL_PRICE_KSH,
    durationMonths: 1,
    description: "Podcasti monthly subscription (1 month)",
  };
}
