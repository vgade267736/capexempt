import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Inbox · capexempt",
  description: "Your application inbox, sorted: interviews, assessments, offers, rejections, verification codes and recruiter mail, matched to your applications.",
};

export default function InboxLayout({ children }: { children: React.ReactNode }) {
  return children;
}
