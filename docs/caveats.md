# Using FDMT for dedispersion is an option in the pipeline BUT I don't recommend it (I recommend pyfdmt)

FDMT's initalization method does some weird stuff if unaccounted for (see secon 7.5 of my thesis) and this has not been accounted for in the pipeline.
The changes that would need to be made are altering the initalization so it's using the correct dispersive smearing, changing the significance calculation in `riptide`, and changing the significant calculation in `single_pulse_search`.

## Altering the initialization
The problem with brute-force dedispersing and then applying FDMT is that the FDMT initialization step doesn't know the brute-force dedispersion has happened. This is fine for the main functionality of FDMT when calculating the shift between channels since it doesn't matter. It does matter when calculating the intrachannel dispersive smearing for the initialization step.

This would need to be changed (and would probably be a bit of a headache . . . or quite a large headache).

If you want to use fdmt the other option is to amp up the memory requirements so you can process the DM trials for half of the arc for each coherent DM all at once, so you only need to brute force dedisperse to the coherent DM of the file, and then the intrachannel dispersive smearing will be correct. Be warned, you may run into open file limits doing this. It would also mean altering fdmt to be able to handle negative DMs in order to process the half of the arc below the coherent DM. Personally, this option seems like less of a pain to implement.

