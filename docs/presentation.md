# Group 10 presentation notes

The first sixteen slides tell the story. Slide 17 reproduces the opening
example and slide 18 lists the sources and AI assistance. Decide who will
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
The table on slide 17 is another fallback.

## Speaking cues

| Slides | What to explain |
|---|---|
| 1–2 | Ask the audience to compare the total lengths of the stacked bars, then the lengths of individual segments. BBRv1 has the 88 ms path in this example. This alone cannot separate controller choice from RTT. |
| 3–4 | Explain how ACK-driven growth, elapsed time since a loss and bandwidth probing respond differently to path length. These are plausible mechanisms. We measure shares without isolating every controller phase. |
| 5–7 | Trace a data packet and its ACK. The access delay appears twice in each direction. A one-way bottleneck delay of 1 ms adds 2 ms to the RTT. Divide delivered application bytes by the same 58-second interval. Compute Jain's index for each run before taking any means. |
| 8–9 | Read both rows of the figure. A low Jain index identifies uneven allocation. The sign of the long-minus-short share gap identifies who benefits. CUBIC's fairness rises from 4× to 8× when the queue doubles, but falls when the queue stays at 76 packets. |
| 10 | Pick one controller and follow it across the three positions. Each point includes two assignments of the other controllers per RNG run. The three points are conditional means from different experiments. They need not add up to 100%. |
| 11 | Start at the point where the two series meet. At 4×, the one-BDP cap rounds up to 76 packets. Follow the endpoints in both directions. Increasing the queue with RTT changes the apparent relationship between RTT and fairness. |
| 12–13 | Read the change column as FQ-CoDel minus FIFO. The minimum share is taken within each run. At one BDP, FQ-CoDel cuts mean one-way IP delay by 57.9 ms, with a goodput reduction of 0.245 Mb/s and a loss increase of 2.48 percentage points. At four BDP, CUBIC gets more than half the FIFO payload. |
| 14–15 | A paused application can leave TCP with pending data. An empty queue sample is a snapshot. The congestion window is a sending limit. The in-flight trace measures outstanding bytes. The triangle marks a window of 4,294,967,295 bytes outside the plot scale. |
| 16–18 | Compare the 360 group means with the 1,800 individual pairs. A better five-run mean does not guarantee improvement on every trial. State the limits of the model. Show the demo and acknowledge the sources. |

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
