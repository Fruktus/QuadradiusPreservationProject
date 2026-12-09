import { apiFetch } from "./api"

export type LeaderboardEntry = {
  position: number
  username: string
  // null if the player has no rating yet
  rating: number | null
}

// Always the current month, the server decides which one that is
export type Leaderboard = {
  year: number
  month: number
  entries: LeaderboardEntry[]
}

export type LeaderboardResult = { status: "ok"; leaderboard: Leaderboard } | { status: "error" }

export async function fetchLeaderboard(): Promise<LeaderboardResult> {
  try {
    const res = await apiFetch("/api/v1/leaderboard")
    if (!res.ok) return { status: "error" }
    const body = (await res.json()) as { leaderboard: Leaderboard }
    return { status: "ok", leaderboard: body.leaderboard }
  } catch (e) {
    console.error("failed to load leaderboard:", e)
    return { status: "error" }
  }
}
