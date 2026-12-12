import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"

import type { Frequency } from "../types"

export default function FrequencyChart({ rows, color }: { rows: Frequency[]; color: string }) {
  const displayed = rows.slice(0, 6)
  return (
    <div className="frequency-chart">
      <ResponsiveContainer width="100%" height={Math.max(124, displayed.length * 33 + 28)}>
        <BarChart layout="vertical" data={displayed} margin={{ left: 0, right: 12, top: 2, bottom: 0 }}>
          <XAxis type="number" allowDecimals={false} tickLine={false} axisLine={false} tick={{ fill: "#566577", fontSize: 11 }} />
          <YAxis
            type="category"
            dataKey="name"
            width={112}
            axisLine={false}
            tickLine={false}
            tick={{ fill: "#39495d", fontSize: 11 }}
            tickFormatter={(name: string) => name.length > 17 ? `${name.slice(0, 16)}…` : name}
          />
          <Tooltip labelStyle={{ color: "#142338" }} cursor={{ fill: "#f2f6fc" }} />
          <Bar dataKey="count" name="Postings" barSize={12} radius={[0, 4, 4, 0]} isAnimationActive={false}>
            {displayed.map(({ name }) => <Cell key={name} fill={color} />)}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <details className="chart-details">
        <summary>View counts and percentages</summary>
        <ul>
          {displayed.map(({ name, count, percent }) => (
            <li key={name}><span>{name}</span><span>{count} · {percent}%</span></li>
          ))}
        </ul>
      </details>
    </div>
  )
}
