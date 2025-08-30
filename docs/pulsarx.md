Note: Using PulsarX in the pipeline is optional. If you don't wish to use it at all just change the config:
Set `pulsarx_fold` to `False` in `sift_fft` and make sure `dedisp_method` is set to `pyfdmt` or `fdmt`


I set up Pulsarx as an apptainer container.

It no longer reflects the latest version of pulsarx and doubtless could be updated. I made several edits to the code to make it work for the pipeline. I found it easiest to do this by making a "sandbox" container on a machine where I had sudo access:
```
sudo apptainer build pulsarx.sif docker://ypmen/pulsarx
sudo apptainer build --sandbox pulsarx pulsarx.sif
````
This creates a `pulsarx` directory (this is the sandbozed container), in which you can edit and recompile the code.
Don't forget to run
```
make
make install
```
to compile the changes!
I did this from inside the container (e.g. `apptainer shell --writable --no-home pulsarx` The `--no-home` is necessary because that's where all the PulsarX code is.)


Then you save a version of the sandboxed container as a normal `sif` container. E.g.
```
sudo apptainer build pulsarx_newversion.sif pulsarx
```
This can then be transferred to `cedar`. The path to that container should be put in the pipeline config file,`psr_survey_config.yaml` (`sif:` under `pulsarx:`)

Some of the edits are no longer necessary as there have since been fixes in PulsarX, particularly for writing inf files.

The edits to make PulsarX work with the pipeline were
1. Setting the dm precision higher when writing dat and inf files (instructions below).
2. Changing the dm constant so the same one is used throughtout.
3. A bunch of small fixes which made the inf files write properly
4. I messed with the dat file names a bit to be less long.

1 is still necessary.

It looks like 2 and 3 have been fixed by updates to the code, so if you're making a new apptainer `sif` this should not be a problem. It is worth checking that the channel bandwidth, instrument, and telescope are being written correctly in the inf files though. If they are not the thing to edit is `SubbandDedispersion::makeinf` in `Xlibs/src/module/subdedispersion.cpp`
If you change that function, compile, and rebuild the `sif` and there are still the same issues, check whether `dedisperse_all_fil` still uses subband dedispersion. There were plans to change it to use pfdmt.

4 is not necessary; it was just bugging me, and the naming convention in pulsarx may have since changed. 

# Set DM precision
There are a bunch of places in `Xlibs/src/module/subdedispersion.cpp` where `ss_dm` is set with `setprecision(2)`
This needs to be changed to `setprecision(3)`


