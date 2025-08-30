#!/bin/bash

# use like
# ./set_em_off *.fdmt

module load scipy-stack
source ~/virtualenv/yaml/bin/activate
module load meta-farm

for fdmtfile in "$@"
do
    farmdir=${fdmtfile%.fdmt}
    if [ ! -d "${farmdir}" ]; then
        echo "Setting up farm for ${fdmtfile}"
        python ~/chime_psr_survey_pipeline/setup_fft_farm.py --ffa ${fdmtfile}
        # single_case.sh is the last thing it writes so check that exists
        if [[ -f "${farmdir}/single_case.sh" ]]; then
            cd ${farmdir}
            submit.run 5
            cd ..
        else
            echo "${farmdir}/single_case.sh does not exist - something went wrong in setup"
        fi
    else
        echo "${farmdir} already exists, skipping ${fdmtfile}"
    fi
done
