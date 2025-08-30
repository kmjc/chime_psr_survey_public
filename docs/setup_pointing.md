The point of these scripts is to set up the files and directory structure for you to run the pipeline.

It requires you to already have a survey config yaml.

# `setup_pointing.py`
Given a pointing number `<pointing>`, e.g. 41, it'll setup a subdirectory `point<pointing>`
It assumes a naming convention of survey filterbank files of `<project>_point<pointing>` where `<project>` is the `project_name` given in the survey config file.

Under that assumption it looks for files matching that pattern in the `archive_directory` given in the survey config file. 
It's looking for a group of filterbank files which were all taken on the same MJD, are all above a certain minimum size (`minsize` in the config, 20E9 bytes by default), and that there's one file for each coherent DM listed in the config (this is not done robustly, it checks number of files =  number of coherent DMs). 
The minimum size requirement is there for weird observation failures where only the header of the files was written, or the node died half way through. 20E9 bytes was a good number for the pilot survey, and will need to be adjusted when looking at other areas of the sky or using a different sampling time.

NB it's getting the MJD from the filenames, you can set the expected index of the mjd part of the filename (in a `split("_")`) in the config with `mjd_index`. By default it's assumed to be 3 e.g. `X_X_X_<mjd>_X.fil`.

If it doesn't find a group of files matching those conditions it'll print a (hopefully) helpful message stating the problem. If it does find a good group, it symbolic links them under the `point<pointing>` subdirectory.
	

# `setup_pointing_nearline.py`
After the survey files were moved to nearline I set up this script as a hack.
It does require some additional information. 
Running `python setup_pointing_nearline.py -h` should print some helpful info about the format of those files. Or I shoved the function I used to make those files into the code as `make_lookup_pointing_yamls` (it just doesn't run as part of `__main__`). You just need to feed it a glob expression which will let it find the nearline tar files.

`setup_pointing_nearline.py` looks for files matching the same conditions as `setup_pointing.py`, makes the subdirectory, and untars the files into it.

I was most recently running it on `cedar` when it was semi-dying and recalling files from `nearline` was reeeeally slow. The tar unpack commands are run in a subprocess of the python script and it was taking forever/timing out. In that event I recommend running the script in `--test` mode.
It will make the subdirectory and print the tar commands. Then (in a `screen` session or something similar) `cd` into the subdirectory, copy-paste the tar commands, and let them run.

# `setup_pointing_gwg.py`
You may or may not want to use this.
It sets up a directory structure like

J2100+50
	- mjd1
	- mjd2
	- mjd3

and softlink the file from each mjd into its subdir.

It assuming one observation file per mjd for the candidate, and looks for files in the `archive_directory` given in the survey config file. It also checks the files meet a minimum size requirement, 

It will also update the structure, just adding new MJDs for more recent observations if the directory structure already exists.
Plus, optionally, if you have a file called `ignore_mjds` in the `J2100+50` directory (text file, one mjd per line) , it'll ignore files from those mjds and not re-link them over.
