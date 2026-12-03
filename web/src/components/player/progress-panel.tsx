"use client"

import { useEffect, useState } from "react"

import { formatDate } from "@/lib/format"
import { fetchPlayerProgress, type ChallengeProgress, type ChallengeStatus } from "@/lib/player"
import { sectionTitle, well } from "@/components/player/styles"

type State =
  | { status: "loading" }
  | { status: "ok"; challenges: ChallengeProgress[] }
  | { status: "forbidden" }
  | { status: "error" }

// Like a row of indicator lamps on a control panel
const STATUS_VIEW: Record<ChallengeStatus, { label: string; lamp: string }> = {
  not_started: { label: "Not started", lamp: "bg-[#2a0707]" },
  in_progress: { label: "In progress", lamp: "bg-[#e2472f] shadow-[0_0_6px_#e2472f]" },
  completed: { label: "Completed", lamp: "bg-[#5fd35f] shadow-[0_0_6px_#5fd35f]" },
  expired: { label: "Expired", lamp: "bg-[#3a1a1a]" },
}

// Challenge progress is private, so this only works for the logged in player's own name.
  export default function ProgressPanel({ username }: { username: string }) {
  const [state, setState] = useState<State>({ status: "loading" })

  useEffect(() => {
    let cancelled = false
    setState({ status: "loading" })
    void fetchPlayerProgress(username).then((result) => {
      if (!cancelled) setState(result)
    })
    return () => {
      cancelled = true
    }
  }, [username])

  return (
    <section aria-labelledby="progress-title">
      <h2 id="progress-title" className={sectionTitle}>
        Challenges
      </h2>
      {state.status === "loading" && <Notice>loading...</Notice>}
      {state.status === "error" && <Notice>could not load progress</Notice>}
      {state.status === "forbidden" && <Notice>progress is only visible to its owner</Notice>}
      {state.status === "ok" &&
        (state.challenges.length === 0 ? (
          <Notice>no challenges right now</Notice>
        ) : (
          <ul className="flex flex-col gap-2">
            {state.challenges.map((challenge) => (
              <ChallengeRow key={challenge.key} challenge={challenge} />
            ))}
          </ul>
        ))}
    </section>
  )
}

function Notice({ children }: { children: React.ReactNode }) {
  return <div className={`${well} px-3 py-6 text-center font-dotmatrix text-lg text-[#b97070]`}>{children}</div>
}

function ChallengeRow({ challenge }: { challenge: ChallengeProgress }) {
  const view = STATUS_VIEW[challenge.status] ?? STATUS_VIEW.not_started
  const completed = challenge.completed_at ? formatDate(challenge.completed_at) : ""
  const ends = challenge.expires_at ? formatDate(challenge.expires_at) : ""

  let note = ""
  if (challenge.status === "completed" && completed) note = `Completed ${completed}`
  else if (challenge.status === "expired" && ends) note = `Ended ${ends}`
  else if (ends) note = `Ends ${ends}`

  return (
    <li className={`${well} flex items-start gap-3 px-3 py-2.5`}>
      <span
        aria-hidden="true"
        className={`mt-1 h-3 w-3 shrink-0 rounded-full border border-[#200404] ${view.lamp}`}
      />
      <div className="min-w-0 flex-1">
        <div className="break-words font-rajdhani text-[13px] font-bold uppercase leading-tight tracking-[1px] text-input-text">
          {challenge.name}
        </div>
        {challenge.summary && (
          <p className="m-0 mt-0.5 whitespace-pre-line break-words font-rajdhani text-[13px] font-bold leading-snug tracking-wide text-[#b97070]">
            {challenge.summary}
          </p>
        )}
        {note && (
          <div className="mt-1 font-rajdhani text-[11px] font-bold uppercase tracking-[1px] text-[#8a5555]">{note}</div>
        )}
      </div>
      <span className="shrink-0 font-rajdhani text-[11px] font-bold uppercase tracking-[1px] text-[#b97070]">
        {view.label}
      </span>
    </li>
  )
}
