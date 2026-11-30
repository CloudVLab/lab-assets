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

"""An Actor-Critic model to show reinforcement learning on the cloud."""

import numpy as np
import tensorflow as tf
from tensorflow.keras import layers
from tensorflow.keras.models import Model

CLIP_EDGE = 1e-8


# Create agent components
def build_networks(
        state_shape, action_size, learning_rate,
        critic_weight, hidden_neurons, entropy):
    """Creates Actor Critic Neural Networks.

    Creates a two hidden-layer Policy Gradient Neural Network. The loss
    function is altered to be a log-likelihood function weighted
    by an action's advantage (passed via y_true).

    Args:
        state_shape: a tuple of ints (or int) representing the observation space.
        action_size (int): the number of possible actions.
        learning_rate (float): the neural network's learning rate.
        critic_weight (float): how much to weigh the critic's training loss.
        hidden_neurons (int): the number of neurons to use per hidden layer.
        entropy (float): how much to encourage exploration versus exploitation.
    """
    input_shape = state_shape if isinstance(state_shape, tuple) else (state_shape,)
    state_input = layers.Input(shape=input_shape, name='frames')

    actor_1 = layers.Dense(hidden_neurons, activation='relu')(state_input)
    actor_2 = layers.Dense(hidden_neurons, activation='relu')(actor_1)
    probabilities = layers.Dense(action_size, activation='softmax')(actor_2)

    critic_1 = layers.Dense(hidden_neurons, activation='relu')(state_input)
    critic_2 = layers.Dense(hidden_neurons, activation='relu')(critic_1)
    values = layers.Dense(1, activation='linear')(critic_2)

    def actor_loss(y_true, y_pred):
        y_pred_clipped = tf.clip_by_value(y_pred, CLIP_EDGE, 1 - CLIP_EDGE)
        log_lik = y_true * tf.math.log(y_pred_clipped)
        entropy_loss = y_pred * tf.math.log(y_pred_clipped)
        return tf.reduce_sum(-log_lik) - (entropy * tf.reduce_sum(entropy_loss))

    # Train both actor and critic at the same time.
    actor = Model(inputs=state_input, outputs=[probabilities, values])
    actor.compile(
        loss=[actor_loss, 'mean_squared_error'],
        loss_weights=[1.0, critic_weight],
        optimizer=tf.keras.optimizers.Adam(learning_rate=learning_rate))

    critic = Model(inputs=state_input, outputs=values)
    policy = Model(inputs=state_input, outputs=probabilities)
    return actor, critic, policy


class Memory():
    """Sets up a memory replay for actor-critic training.

    Args:
        gamma (float): The "discount rate" used to assess state values.
        batch_size (int): The number of elements to include in the buffer.
    """
    def __init__(self, gamma, batch_size):
        self.buffer = []
        self.gamma = gamma
        self.batch_size = batch_size

    def add(self, experience):
        """Adds an experience into the memory buffer.

        Args:
            experience: (state, action, reward, done, state_prime_value) tuple.
        """
        self.buffer.append(experience)

    def check_full(self):
        return len(self.buffer) >= self.batch_size

    def sample(self):
        """Returns formatted experiences and clears the buffer.

        Returns:
            (tuple): A tuple of arrays with structure (
                states, actions, rewards, dones, state_prime_values
            )
        """
        # Columns have different data types, so unzip tuples before converting.
        batch = list(zip(*self.buffer))
        states_mb = np.array(batch[0], dtype=np.float32)
        actions_mb = np.array(batch[1], dtype=np.int8)
        rewards_mb = np.array(batch[2], dtype=np.float32)
        dones_mb = np.array(batch[3], dtype=np.int8)
        value_mb = np.array(batch[4], dtype=np.float32).reshape(-1)
        self.buffer = []
        return states_mb, actions_mb, rewards_mb, dones_mb, value_mb


class Agent():
    """Sets up a reinforcement learning agent to play in a game environment."""
    def __init__(self, actor, critic, policy, memory, action_size):
        """Initializes the agent with Actor-Critic networks and memory.

        Args:
            actor: The combined actor-critic training model.
            critic: The critic model created from build_networks().
            policy: The policy model created from build_networks().
            memory: A Memory class object.
            action_size (int): The number of possible actions to take.
        """
        self.actor = actor
        self.critic = critic
        self.policy = policy
        self.action_size = action_size
        self.memory = memory

    def act(self, state):
        """Selects an action for the agent to take given a game state.

        Args:
            state (list of numbers): The state of the environment to act on.

        Returns:
            (int) The index of the action to take.
        """
        # If not acting randomly, take action with highest predicted value.
        state_batch = np.expand_dims(state, axis=0)
        probabilities = self.policy(state_batch, training=False).numpy()[0].astype(np.float64)
        if not np.all(np.isfinite(probabilities)) or np.sum(probabilities) <= 0:
            probabilities = np.ones(self.action_size, dtype=np.float64) / self.action_size
        else:
            probabilities = probabilities / np.sum(probabilities)
        action = np.random.choice(self.action_size, p=probabilities)
        return action

    def learn(self):
        """Trains the Actor-Critic network based on stored experiences."""
        gamma = self.memory.gamma
        experiences = self.memory.sample()
        state_mb, action_mb, reward_mb, dones_mb, next_value = experiences

        # One hot encode actions
        actions = np.zeros([len(action_mb), self.action_size], dtype=np.float32)
        actions[np.arange(len(action_mb)), action_mb] = 1

        # Apply TD(0)
        discount_mb = reward_mb + next_value * gamma * (1 - dones_mb)
        state_values = self.critic(state_mb, training=False).numpy()
        advantages = discount_mb - state_values.reshape(-1)
        self.actor.train_on_batch(
            state_mb,
            [actions * advantages[:, np.newaxis], discount_mb[:, np.newaxis]])
