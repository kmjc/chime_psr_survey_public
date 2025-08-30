import sys
sys.path.append("/home/psr")

import cPickle, glob, ubc_AI
from ubc_AI.data import pfdreader
AI_PATH = '/'.join(ubc_AI.__file__.split('/')[:-1])
print("Loading classifier")
classifier = cPickle.load(open(AI_PATH+'/trained_AI/clfl2_PALFA.pkl','rb'))
print("Classifier loaded")
#classifier = cPickle.load(open(AI_PATH+'/trained_AI/clfl2_BD.pkl','rb'))
#pfdfile = glob.glob('*.pfd') + glob.glob('*.ar') + glob.glob('*.ar2') + glob.glob('*.spd')
pfdfile = sorted(glob.glob("folded_cands_*/*.pfd"))
print("Found "+str(len(pfdfile))+" pfd files")
print("Classifying")
AI_scores = classifier.report_score([pfdreader(f) for f in pfdfile])
print("Classified all candidates")

print("Writing to clfresult.txt")
text = '\n'.join(['%s %s' % (pfdfile[i], AI_scores[i]) for i in range(len(pfdfile))])
fout = open('clfresult.txt', 'w')
fout.write(text)
fout.close()
print("Done")
