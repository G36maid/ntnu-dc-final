# Group 10 presentation notes

The first fourteen slides tell the story. Slide 15 reproduces the opening
example and slide 16 lists the sources and AI assistance. Decide who will
speak and run the demo during rehearsal.

## Prepare the room

From a configured checkout, run the following before presenting.

```sh
make test
make demo
```

Open the team PDF and `results/demo/figures/goodput_flows.pdf` locally.
Keep the terminal in the repository root. The demo and the final sweep
use different directories. Never launch the full sweep on stage.

To show new simulations, choose a **fresh** output directory for the live pair.

```sh
make demo RESULTS=results/live
```

Open `results/live/figures/goodput_flows.pdf`. If the directory already
contains matching runs, the runner prints `skip` after verifying the
checksums. Describe this as a cached replay. If the machine is offline
or slow, use the precomputed chart and say that it was generated earlier.
The table on slide 15 is another fallback.

## Speaking cues

| Slides | What to explain |
|---|---|
| 1–2 | Ask the audience to compare the total lengths of the stacked bars, then the lengths of individual segments. BBRv1 has the 88 ms path in this example. This alone cannot separate controller choice from RTT. |
| 3–4 | Trace one data packet and its ACK. The access delay appears twice in each direction. A one-way bottleneck delay of 1 ms adds 2 ms to the RTT. The diagram gives propagation delays only. |
| 5–6 | There are 720 settings and five RNG runs per setting. Divide delivered application bytes by the common 58-second interval. Compute Jain's index on those three rates before taking any means. The IP diagnostics continue for one more second. |
| 7–8 | Read both rows of the figure. A low Jain index identifies uneven allocation. The sign of the long-minus-short share gap identifies who benefits. At equal RTT the sign only reflects sender positions. The 76-packet comparison checks the effect of changing the buffer at the same RTTs. |
| 9 | Pick one controller and follow it across the three positions. Each point includes two assignments of the other controllers per RNG run. The three points are conditional means from different experiments. They need not add up to 100%. |
| 10–11 | Read the change column as FQ-CoDel minus FIFO. The smallest flow share is the minimum within each run. Give the audience the goodput and loss changes alongside fairness. Point out how the result changes across buffer sizes. |
| 12–13 | A paused application can leave TCP with pending data. An empty queue sample is a snapshot. The congestion window is a sending limit. The in-flight trace measures outstanding bytes. A triangle, if present, marks a window of 4,294,967,295 bytes outside the plot scale. |
| 14–16 | Distinguish the illustrative pair from the full grid. Explain a case in which the queue switch helps and a case where its cost matters. State the limits of the model. Show the demo and acknowledge the sources. |

## Questions to practice

**Why use all six mixed orders?** With one fixed order, controller and
path are tied together. Rotating the order gives each controller the short,
middle and long paths equally often. The homogeneous experiment separately
checks how each controller competes with itself.

**Why match the starts?** A small lead can matter during startup. The same
run number gives both queues the same three application starts. Subtracting
within each run controls for those offsets. The error bars describe sample
variation over five run numbers. They are not confidence intervals.

**Why can total goodput stay below 10 Mb/s?** The link carries protocol
headers and retransmissions. The numerator counts only payload delivered
by the deadline. Startup and underutilization can also reduce the rate.

**Why report delay above propagation?** A change in which path carries
more traffic can move the packet-weighted mean even if each path's queue
delay stays constant. Subtracting half the path's base RTT before averaging
across the three paths helps separate these effects. Serialization remains.

**Does FQ-CoDel guarantee equal shares?** Per-flow scheduling changes how
backlogged flows compete. The senders still differ in demand, response to
loss and RTT. The experiment changes scheduling and active queue management
together, so it cannot assign a separate causal effect to each.

**How far do the results generalize?** Here BBR means the ns-3.48
BBRv1 model. These results cover three TCP flows on a single simulated
bottleneck with fixed endpoints and no competing cross traffic. Newer BBR
versions and live deployments require separate measurements.
