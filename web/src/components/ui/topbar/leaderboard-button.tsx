import { topbarBtnClass } from "@/components/ui/topbar/topbar-button"

export default function LeaderboardButton() {
  return (
    <a
      href="/leaderboard"
      target="_blank"
      rel="noopener noreferrer"
      title="This month's leaderboard"
      className={topbarBtnClass("orange")}
    >
      Leaderboard
    </a>
  )
}
