This is the (somewhat hacky) pipeline made to run a semi-coherent dedispersion search of CHIME filterbank files on a computing cluster. It is described in my thesis https://open.library.ubc.ca/soa/cIRcle/collections/ubctheses/24/items/1.0449784  
The starting point is several filterbank files from observing the same pointing on the same day, each coherently dedispersed to a different DM. These coherent DMs should be coarsely spaced over the desired range of trial DMs.    
An example dedispersion plan for this is included in the survey configuration file.

The documentation assumes that you are working with a cluster set up like the Digital Research Alliance's `cedar`. Namely, you submit jobs using slurm, can load environment modules, and have access to the chime-psr environment, and one which includes presto.

Different stages of the pipeline have different software and environment requirements, these are described in _

# Set up the different environments needed
Different stages of the pipeline have different software and environment requirements, often based on what was readily available at the time. 

If running this as part of the digital research alliance and the UBC pulsar group, you should already have access to the `chime-psr` module, and a `presto` module.

PICS AI and PulsarX run through apptainer images, these can be found under `project/kc_pipeline_resources`
(if you want to recreate the PulsarX image see notes in [PulsarX](docs/pulsarx.md))  

You will also need virtual environments able to run (and feel free to combine these if you like)
- `pyyaml`
- `riptide`
- `iqrm`
- `pyfdmt`

On Alliance clusters you can create virtual environments using the instructions here https://docs.alliancecan.ca/wiki/Python#Creating_and_using_a_virtual_environment (and you do need to do `module load scipy-stack` before `source`ing the environment)  

`pyyaml` is a standard package and can just be installed with `pip`. This (plus `scipy-stack`) is all you need to be able to run `pipeline.py` but this can easily be combined with one of the other environments below.  
`riptide` is available here https://github.com/v-morello/riptide  
`iqrm` is available here https://github.com/v-morello/iqrm  
`pyfdmt` is available here https://bitbucket.org/vmorello/pyfdmt but requires a few small edits to make it work with the pipeline, see [pyfdmt](docs/pyfdmt.md)  

If you are using FDMT instead of pyfdmt, you will also need the FDMT code. You just need to checkout the repo and record the path in the survey config file. The version used in my thesis is https://github.com/chime-sps/FDMT/tree/cedar-20240416  

If something's gone horribly wrong and everything is broken, I've put the output of a `pip list` for each environment in [Environments](docs/environments.md).

# Create a configuration file for the survey
Follow the format shown. Hopefully the included example/s (`psr_survey_config.yaml`) explain each part well enough.

Key things to inspect/change are:
- the `slurm` options. These are the account under which you which to submit jobs, an email for notifications, and what notifications you want.
- where to look for files (`archive_directory`)
- the paths near the top, pointing to various git repos and environments.
- paths to a couple of apptainer `.sif` files (just search for `.sif` they'll pop up, there's one for PulsarX and one for PICS).
- bindings for apptainer commands (under pulsarx and quickclf)
- the path to the riptide configuration file `ffa:riptide_config` (this can be relative to the directory containing the survey config file, or an absolute path)
- the coherent dms (`coherent_dms`) and dedispersion plan (`dedisp_plan`)
- accelsearch options `fft`
- sifting options `sift_fft`
- additional birdies or files containing extra channels to zap. Examples of these can be found in `rrg-istairs-ad/kc_pipeline_resources` on `cedar`/`fir`

`psr_survey_config_partition.yaml` is a good default. It's the same as `psr_survey_config.yaml` but the times have been adjusted to match the `cedar` partitions, 3hr and 12hr. If jobs are <3hrs they all go into the same allocation pool in the scheduler so there's no point in requesting less than 3 hours for a job. Thus, in this version of the config file, and time <3hrs is changed to 3hrs.


# Set up your observation files etc
You will need to `module load scipy-stack` and `source` an environment which contains `pyyaml`.
Run the `setup_pointing.py` script to do this. You should now have a nice subdirectory containing softlinks to your files.

There are several `setup_pointing` scripts which are hacks for slightly different situations. See `setup_pointing` for more details on each.

# Run the pipeline
## tl; dr
Go into the subdirectory and run the pipeline.

You will need to `module load scipy-stack` and `source` an environment which contains `pyyaml`.

Remember to feed it a configuration file
e.g.
`python ~/chime_psr_survey_pipeline/pipeline.py -c <path_to_config>`

It should print a bunch of things informing you that it's submitted a bunch of jobs, up to one to submit the fft search. `sq` should show this is true.

The fft search runs as a META Farm (see Debugging for more details) and will set further jobs running when it finishes.

You will end up with a `globus_sync` directory, on the same level as the pointing directory, containing a `tar` file with prepfolds of accelsearch candidates (organised into subdirectories based on their PICS ranking), ffa candidate plots, and a single_pulse_search plot.

From this point you can also prepfold FFA candidates. Make a riptide `candidates_followup.csv` containing just the candidates you'd like to fold (for more details see "Pipeline Stages and Flow") and run `python ffa_fold.py`.
You will end up with additional `tar` files in the `globus_sync` directory containing these plots, plus some other info you may wish to preserve about the pipeline run.

# More documentation
For a more in-depth description of the pipeline see [Pipeline Details](docs/pipeline.md)

For information about the PulsarX apptainer setup see [PulsarX](docs/pulsarx.md)

For information about the pyfdmt environment see [pyfdmt](docs/pyfdmt.md)

For more information about what the different python scripts in this repo do, and in particular which pipeline stages correspond to which scripts see [Code Information](docs/code_description.md)

For more information on the various different `setup_pointing` scripts see [Setup Pointing](docs/setup_pointing.md)

For some ideas on where to start when debugging see [Debugging](docs/debugging.md)
