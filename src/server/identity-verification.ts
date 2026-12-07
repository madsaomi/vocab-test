import "server-only";

export type IdentityVerificationResult = {
  status: "skipped" | "verified" | "unavailable";
  allowed: boolean;
  reason?: string;
};

export type IdentityVerificationInput = {
  studentId: string;
  sessionKind: "check" | "followup" | "review";
};

export interface IdentityVerificationProvider {
  verify(input: IdentityVerificationInput): Promise<IdentityVerificationResult>;
}

const disabledProvider: IdentityVerificationProvider = {
  async verify() {
    return {
      status: "skipped",
      allowed: true,
      reason: "identity_verification_disabled",
    };
  },
};

export function isIdentityVerificationEnabled(): boolean {
  return process.env.IDENTITY_VERIFICATION_ENABLED === "true";
}

export function getIdentityVerificationProvider(): IdentityVerificationProvider {
  return disabledProvider;
}
