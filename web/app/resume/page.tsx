import { redirect } from "next/navigation";

// The resume editor moved into Profile (Profile details tab).
export default function ResumeRedirect() {
  redirect("/profile?view=details");
}
