"""Hand-written paraphrases for the plagiarism suite (see plagiarism_suite.py).

Written for Prove's benchmark by reading each source's abstract, introduction and method and rewording it the way a person
hiding plagiarism would: sentences merged, split and reordered, the method and its parts renamed, no citations. They are
paraphrases of published papers kept only as test data for the checker; they must never be presented as original work.
HAND: {case id: (split, source arXiv id, new title, text)}
"""

TRANSFORMER = """
Systems that turn one sequence into another, such as translators, are today mostly built from an encoder and a decoder that
are either recurrent or convolutional, and the strongest of them additionally link the two halves with attention. We put
forward the Concurrent Attention Network (CAN), a much plainer design in which attention does all of the work and there is
neither recurrence nor convolution anywhere. On two translation benchmarks CAN gives better translations, can be
parallelised far more, and needs a good deal less training time. For English to German on WMT 2014 it scores 28.4 BLEU,
which beats every previously reported system, ensembles included, by more than two points. For English to French on WMT
2014 a single CAN model sets a new best BLEU of 41.8 after three and a half days on eight GPUs, only a small share of what
the strongest published models cost to train. CAN also carries over to English constituency parsing, where it does well
with plenty of training data and with little.

For years the leading approach to language modelling, translation and similar sequence problems has been the recurrent
network, especially its gated variants such as the LSTM and the GRU, and much effort has gone into pushing recurrent
language models and encoder-decoder systems further. A recurrent model walks along the input and output one position at a
time: at step t it produces a hidden state from the state at step t-1 and the current input symbol. Because each step waits
for the previous one, the computation inside a single training example cannot be spread out in parallel, and this hurts
most when sequences are long, since memory then also restricts how many examples can be batched together. Tricks such as
factorising the computation or computing conditionally have made these models faster, and the latter has even made them
more accurate, yet the underlying need to compute step by step is still there.

Attention, by contrast, lets a model relate two positions no matter how far apart they are in either sequence, and it has
become a standard ingredient of strong sequence models. Almost always, though, it has been bolted onto a recurrent network.
CAN drops the recurrence altogether and lets attention alone capture the global relations between input and output. As a
result it parallelises much better, and it reaches state-of-the-art translation quality after as little as twelve hours of
training on eight P100 GPUs.

Like most competitive translation models, CAN has an encoder and a decoder. The encoder turns the input symbols x1 to xn
into a sequence z of continuous vectors of the same length; the decoder then reads z and emits the output symbols y1 to ym
one by one, feeding each symbol it has produced back in as input for the next, so it is auto-regressive. Both halves are
built from stacked self-attention and fully connected layers applied at each position separately.

The encoder stacks six identical blocks. Every block has two parts: first, self-attention with several heads, and second,
a small feed-forward network that is applied to each position on its own. Each part is wrapped in a residual connection and
then normalised per layer, so the part's output is the normalisation of its input plus whatever the part computed. All
parts, and the embedding layers too, use a width of 512 so that these residual sums line up. The decoder also stacks six
blocks, but each of its blocks has a third part in between that attends over what the encoder produced, again with
residual connections and layer normalisation around every part. Its self-attention is masked so that a position cannot
look ahead at later positions; since the output embeddings are also shifted right by one, the prediction for position i
can only use the outputs already known before i.

An attention function takes a query together with a collection of key and value vectors and returns a vector: a weighted
average of the values, where each value's weight reflects how well the query matches that value's key. The variant used
in CAN, which we call scaled product attention, works with queries and keys of size dk and values of size dv. The query is
multiplied with every key, each product is divided by the square root of dk, and a softmax turns the results into the
weights. In practice many queries are handled at once by stacking them into a matrix Q, with the keys and values stacked
into K and V in the same way. Additive attention, which scores a query against a key with a one-hidden-layer network, and
plain dot-product attention are the two usual choices; ours is the dot-product kind apart from the scaling. In theory the two
cost about the same, but the dot-product form runs much faster and uses less memory, because it maps onto heavily optimised
matrix multiplication. With small dk they behave alike, while for larger dk unscaled dot products do worse than additive
attention. Our explanation is that with large dk the products become large, which drives the softmax into flat regions where
its gradients nearly vanish: if the entries of q and k are independent with zero mean and unit variance, their dot product has
zero mean and a variance of dk. Dividing by the square root of dk removes this effect.

Rather than one attention function over full-width vectors, CAN projects queries, keys and values h separate times with
different learned linear maps, down to dk, dk and dv dimensions. Attention runs on all of these projected copies in
parallel, each producing dv-dimensional outputs, and the outputs are joined and projected once more to give the result.
Using several heads lets the model attend at the same time to different kinds of information at different positions,
which a single averaging head would blur together. We use eight heads, each with dk equal to dv equal to 64.
"""

RESNET = """
It is well known that the deeper a neural network gets, the harder it becomes to train. This paper describes Bypass
Learning, a framework that makes it practical to train networks far deeper than earlier ones. The idea is to have groups of
layers learn a correction to their own input instead of learning the target function from nothing. We give extensive
evidence that such bypass networks are easier to optimise and keep gaining accuracy as they get much deeper. On ImageNet we
test bypass networks of up to 152 layers, eight times the depth of VGG networks yet cheaper to run, and an ensemble of them
reaches 3.57% error on the test set, which took first place in the ILSVRC 2015 classification task. We also study networks
of 100 and 1000 layers on CIFAR-10. Because representation depth matters so much for visual recognition, our very deep
representations alone give a 28% relative gain on COCO object detection, and bypass networks were the basis of our winning
entries for ImageNet detection and localisation and COCO detection and segmentation in the 2015 competitions.

Deep convolutional networks have produced one breakthrough after another in image classification. They combine low-,
mid- and high-level features with a classifier in a single network trained end to end, and stacking more layers makes the
feature hierarchy richer. The best ImageNet results all rely on very deep models of sixteen to thirty layers, and many other
hard recognition tasks have profited from depth as well. This raises an obvious question: does stacking more layers always
give a better network? Vanishing and exploding gradients, which stop training from converging at all, used to stand in the
way of an answer, but careful initialisation and normalisation layers inside the network have largely fixed that, so that
networks with tens of layers do start converging under stochastic gradient descent and backpropagation.

Once deeper networks converge, however, another problem shows up, which we call degradation. As depth increases, accuracy
first saturates, which may be expected, and then falls quickly. Surprisingly this is not overfitting: making an already deep
enough model deeper raises its error on the training data itself, as earlier reports found and our own experiments confirm.
So not every network is equally easy to optimise. Think of a shallow network and a deeper version of it with extra layers on
top. The deeper one has an obvious solution that is at least as good: copy the trained shallow layers and make the extra
layers compute the identity. Hence the deeper network should never have higher training error than the shallow one. Yet the
solvers we have cannot find solutions as good as this hand-built one, at least not in reasonable time.

Bypass Learning tackles degradation directly. Suppose a few stacked layers, not necessarily the whole network, should
compute some mapping H(x) of their input x. Instead of asking them to produce H(x), we ask them to produce the difference
F(x) = H(x) - x, and add x back afterwards, so the block outputs F(x) + x. If several nonlinear layers can approximate
complicated functions, which is the usual assumption although it remains open, they can just as well approximate this
difference, provided input and output have the same size. Both forms can in principle represent the target, but they need
not be equally easy to learn. Our guess is that the difference form is easier to optimise. In the extreme case where the
identity is the best mapping, it is simpler to drive F to zero than to make a pile of nonlinear layers reproduce the
identity. This choice is motivated by the degradation results: if extra layers could simply act as identities, a deeper
network would never train worse than a shallower one, so degradation suggests that solvers struggle to express the identity
with several nonlinear layers.

In a feed-forward network, F(x) + x is obtained with bypass links, connections that jump over one or more layers. Our bypass
links just pass their input through unchanged and add it to the output of the layers they skip. They add no parameters and
no computation, the whole network still trains end to end with SGD and backpropagation, and it can be built in standard
libraries such as Caffe without changing the solver. Our ImageNet experiments show the degradation problem and evaluate
the method: very deep bypass networks are easy to optimise, while the corresponding plain networks, which just stack
layers, have higher training error as they get deeper; and bypass networks turn the extra depth into clearly better
accuracy than earlier networks. CIFAR-10 shows the same behaviour, so the optimisation difficulty and our fix are not tied
to one dataset; there we train models with more than 100 layers and try models with more than 1000. Our 152-layer bypass
network is the deepest ever reported on ImageNet while still costing less than VGG networks, our ensemble's 3.57% top-5
error won ILSVRC 2015 classification, and the same deep features won the detection, localisation and segmentation tracks,
which suggests that learning corrections rather than full mappings is a general principle that should help in other vision
and non-vision problems too.
"""

DROPOUT = """
Large feed-forward networks trained on small datasets tend to generalise badly to data they have not seen. We show that
this overfitting shrinks dramatically if, for every training example, a random half of the hidden units is switched off,
a procedure we call stochastic silencing. Silencing stops groups of units from co-adapting, that is, from becoming useful
only in combination with a few particular other units. Each unit is instead pushed to detect something that helps the
network give the right answer across the enormous number of different internal contexts it may find itself in. Stochastic
silencing improves results substantially on many benchmarks and sets new records in speech and object recognition.

A feed-forward network places layers of nonlinear hidden units between input and output, and by adjusting the weights that
feed each hidden unit it learns feature detectors from which the right output can be predicted for a given input. When the
mapping from input to output is complex and there are enough hidden units to capture it, many quite different weight
settings will fit the training data almost exactly, all the more so when labelled data are scarce. These settings disagree
on new data, and nearly all of them do worse there than on the training set, because their detectors have learned to work
together on the training examples rather than in general.

Silencing units at random counters exactly this kind of co-adaptation. Every time an example is presented, each hidden unit
is removed from the network with probability one half, so no unit can count on any other unit being there. The same
procedure can also be seen as an extremely cheap form of model averaging. Averaging the outputs of a great many different
networks is a reliable way to lower test error, but training many networks separately and running all of them at test time
is expensive on both counts. With random silencing a huge number of different networks is trained in reasonable time: almost
every presentation of every example uses a different network, and all of these networks share the weights of whichever
hidden units are present.

Training uses ordinary mini-batch stochastic gradient descent, with one change to the usual weight penalty. Rather than
penalising the squared L2 norm of all the weights, we cap the L2 norm of the vector of incoming weights of each hidden unit
separately, and whenever an update would exceed the cap, the unit's weights are divided down to satisfy it. Because this is a
hard constraint rather than a penalty, weights cannot blow up however large an update is proposed, which lets us begin with a
very high learning rate that is reduced over time and so explore the space of weights much more widely than methods that
start from small weights with a small learning rate.

At test time we use a single averaged network that keeps every hidden unit but halves its outgoing weights, since twice as
many units are active as during training. This performs almost as well as averaging the predictions of many silenced
networks. For a network with one hidden layer of N units and a softmax output, the averaged network computes exactly the
geometric mean of the label distributions of all 2N possible sub-networks. Unless the sub-networks all agree, its log
probability for the correct label is guaranteed to exceed the average log probability given by the individual sub-networks,
and in regression with linear outputs its squared error is likewise never worse than the sub-networks' average squared error.

Our first experiments used MNIST, the standard benchmark of 60,000 training and 10,000 test images of handwritten digits of
28 by 28 pixels. Test performance there can be raised a great deal with augmented training images, with convolutional
networks that build in knowledge of spatial transformations, or with unsupervised generative pre-training; without any of
those, the best published plain feed-forward network makes 160 test errors. Silencing half the hidden units, with a separate
L2 cap on each unit's incoming weights, cuts this to about 130, and also silencing a random fifth of the input pixels brings it
to about 110. Silencing can be combined with generative pre-training as well, in which case we keep the learning rate small and
drop the weight caps so as not to destroy the features found during pre-training. A publicly available pre-trained deep belief
network makes 118 errors after standard fine-tuning and 92 when fine-tuned with half the hidden units silenced. Pre-training a
deep Boltzmann machine five times with public code and unrolling it gives 103, 97, 94, 93 and 88 errors with standard
back-propagation, but 83, 79, 78, 78 and 77 with silencing; the average of 79 is the best result for methods that use neither
prior knowledge nor enlarged training sets.

We then turned to TIMIT, a common benchmark for small-vocabulary recognition of clean speech. Speech recognisers handle
variation over time with hidden Markov models and need an acoustic model that scores how well each frame of acoustic features
matches each state of each HMM. Deep pre-trained feed-forward networks that map a short window of frames to a distribution over
HMM states have recently beaten Gaussian mixture models on TIMIT and on more realistic large-vocabulary tasks. We report the
frame classification error on the TIMIT core test set when the window's centre frame is assigned to the HMM state the network
finds most probable; the network sees 21 neighbouring frames, each 10 ms apart.
"""

HAND = {
    "hand_dropout": ("dev", "1207.0580", "Stochastic Silencing of Hidden Units Prevents Co-Adaptation", DROPOUT),
    "hand_transformer": ("test", "1706.03762", "Concurrent Attention Networks for Fast Sequence Transduction", TRANSFORMER),
    "hand_resnet": ("test", "1512.03385", "Bypass Learning: Training Much Deeper Image Classifiers", RESNET),
}
