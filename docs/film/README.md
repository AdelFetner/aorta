# The film

[aorta.mp4](aorta.mp4) is made of Blood too, with [Bloodshot](https://github.com/anomalyco/bloodshot):

- [aorta_blood.blood](aorta_blood.blood) is the liquid. It is a simulation: up to 200,000 particles find their own way into the tubes and through the letters.
- [aorta_film.blood](aorta_film.blood) is the heart, the glass, the light and the camera, path traced.
- [aorta_sound.blood](aorta_sound.blood) is a heart as a stethoscope hears it, and a few faint chords. All of it is computed: no samples.

The numbers are those of [the benchmarks](../benchmarks.md): readings lost when the cloud goes away for 30 seconds and the gateway is killed, the most memory used in those runs, and CPU at 1,000 readings a second. The blood in each tube is in proportion.

To build it, copy the three files into `src/examples/flagship/` of a Bloodshot checkout and build each with `./scripts/bloodshot build`. Then:

```sh
sim=target/aorta_blood.sim
mkdir -p $sim
for part in wound flow rest; do target/aorta_blood $part $sim; done
for test in 0 1 2; do target/aorta_blood tubes $sim $test; done
target/aorta_blood skin $sim 0 3066
target/aorta_sound film.wav
```

The film reads that folder; its frames went through [Open Image Denoise](https://www.openimagedenoise.org).
