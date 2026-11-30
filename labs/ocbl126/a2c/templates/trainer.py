# Copyright 2019 Google Inc. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""A training script to train an RL agent in an OpenAI Gym game."""

import argparse
import json
import os
import shutil
import sys
import tempfile

import gym
import hypertune
import numpy as np
import tensorflow as tf

from . import model


def _parse_arguments(argv):
    """Parses command-line arguments."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--game',
        help='Which open ai gym game to play',
        type=str,
        default='CartPole-v0')
    parser.add_argument(
        '--episodes',
        help='The number of episodes to simulate',
        type=int,
        default=2000)
    parser.add_argument(
        '--learning_rate',
        help='Learning rate for the neural network',
        type=float,
        default=0.0005)
    parser.add_argument(
        '--critic_weight',
        help='Weight for the critic loss',
        type=float,
        default=0.95)
    parser.add_argument(
        '--hidden_neurons',
        help='The number of neurons to use per layer',
        type=int,
        default=128)
    parser.add_argument(
        '--gamma',
        help='The gamma or "discount" factor to discount future states',
        type=float,
        default=0.995)
    parser.add_argument(
        '--batch_size',
        help='Number of transitions to collect before each update',
        type=int,
        default=32)
    parser.add_argument(
        '--entropy',
        help='Entropy regularization coefficient',
        type=float,
        default=0.0001)
    parser.add_argument(
        '--print_rate',
        help='How often to print the score, 0 if never',
        type=int,
        default=0)
    parser.add_argument(
        '--job-dir',
        help='Directory where to save the given model',
        type=str,
        default='models/')
    parser.add_argument(
        '--eval_rate',
        help="""While training, perform an on-policy simulation and record
        metrics to tensorboard every <eval_rate> steps, 0 if never. Use
        higher values to avoid hyperparameter tuning "too many metrics"
        error""",
        type=int,
        default=50)
    return parser.parse_known_args(argv)


def _resolve_output_path(job_dir, trial_id):
    """Resolves per-trial output directory, mapping gs:// to /gcs/ on Vertex AI."""
    base = job_dir.rstrip('/')
    path = '{}/trial_{}'.format(base, trial_id) if trial_id else base
    if path.startswith('gs://') and os.path.isdir('/gcs'):
        return '/gcs/' + path[5:]
    return path


def _run(game, network_params, memory_params, ops):
    """Sets up and runs the gaming simulation.

    Initializes TensorFlow, the training agent, and the game environment.
    The agent plays the game from the starting state for a number of
    episodes set by the user.

    Args:
      game: Name of the OpenAI Gym environment.
      network_params: Tuple of network hyperparameters.
      memory_params: Tuple of replay buffer hyperparameters.
      ops: Namespace of training run options from _parse_arguments.
    """
    # Setup TensorBoard Writer.
    trial_id = (
        os.environ.get('CLOUD_ML_TRIAL_ID')
        or json.loads(os.environ.get('TF_CONFIG', '{}')).get('task', {}).get('trial', '')
    )
    output_path = _resolve_output_path(ops.job_dir, trial_id)
    if not output_path.startswith('gs://'):
        os.makedirs(output_path, exist_ok=True)
    summary_writer = tf.summary.create_file_writer(output_path)
    hpt = hypertune.HyperTune()

    env = gym.make(game)
    agent = _create_agent(env, network_params, memory_params)
    rewards = []

    def _train_or_evaluate(episode, print_score, training=False):
        """Runs a gaming simulation and logs score if enabled."""
        reward = _play(agent, env, training)
        if print_score:
            print(
                'Train - ',
                'Episode: {}'.format(episode),
                'Total reward: {}'.format(reward),
            )
        return reward

    for episode in range(1, ops.episodes + 1):
        print_score = ops.print_rate and episode % ops.print_rate == 0
        get_summary = (
            (ops.eval_rate and episode % ops.eval_rate == 0)
            or episode == ops.episodes
        )
        rewards.append(_train_or_evaluate(episode, print_score, training=True))

        if get_summary and rewards:
            avg_reward = float(sum(rewards) / len(rewards))
            with summary_writer.as_default():
                tf.summary.scalar('eval_reward', avg_reward, step=episode)
            summary_writer.flush()
            hpt.report_hyperparameter_tuning_metric(
                hyperparameter_metric_tag='avg_reward',
                metric_value=avg_reward,
                global_step=episode)
            print(
                'Eval - ',
                'Episode: {}'.format(episode),
                'Average Reward: {}'.format(avg_reward),
            )
            rewards = []

    env.close()
    summary_writer.close()

    model_filename = 'policy.keras'
    with tempfile.TemporaryDirectory() as tmp_dir:
        local_model_path = os.path.join(tmp_dir, model_filename)
        agent.policy.save(local_model_path)
        if output_path.startswith('gs://'):
            from google.cloud import storage
            bucket_name, blob_prefix = output_path[5:].split('/', 1)
            storage_client = storage.Client()
            bucket = storage_client.bucket(bucket_name)
            blob = bucket.blob(blob_prefix.rstrip('/') + '/' + model_filename)
            blob.upload_from_filename(local_model_path)
        else:
            shutil.copy2(local_model_path, os.path.join(output_path, model_filename))


def _play(agent, env, training):
    """Plays through one episode of the game.

    Args:
      agent: The actor learning to play in the given environment.
      env: The environment for the agent to act in.
      training (bool): True if the agent is training.
    """
    episode_reward = 0  # The total reward for an episode.
    state = np.asarray(env.reset(), dtype=np.float32)  # Get start state.
    done = False

    while not done:
        action = agent.act(state)
        state_prime, reward, done, _ = env.step(action)
        state_prime = np.asarray(state_prime, dtype=np.float32)
        episode_reward += reward
        next_value = agent.critic(
            np.expand_dims(state_prime, axis=0), training=False).numpy()
        agent.memory.add((state, action, reward, done, next_value))

        if training and agent.memory.check_full():
            agent.learn()

        state = state_prime  # st+1 is now our current state.

    return episode_reward


def _create_agent(env, network_params, memory_params):
    """Creates a Reinforcement Learning agent.

    Args:
      env: The environment for the agent to act in.
      network_params: Parameters to build actor-critic neural networks.
      memory_params: Parameters to an actor-critic memory buffer.

    Returns:
      An RL agent.
    """
    space_shape = env.observation_space.shape
    action_size = env.action_space.n
    actor, critic, policy = model.build_networks(
        space_shape, action_size, *network_params)
    memory = model.Memory(*memory_params)
    return model.Agent(actor, critic, policy, memory, action_size)


def main():
    """Parses command line arguments and kicks off the gaming simulation."""
    args = _parse_arguments(sys.argv[1:])[0]
    network_params = (
        args.learning_rate, args.critic_weight, args.hidden_neurons, args.entropy)
    memory_params = (args.gamma, args.batch_size)
    ops = argparse.Namespace(**{
        'job_dir': args.job_dir,
        'episodes': args.episodes,
        'print_rate': args.print_rate,
        'eval_rate': args.eval_rate
    })
    _run(args.game, network_params, memory_params, ops)


if __name__ == '__main__':
    main()
